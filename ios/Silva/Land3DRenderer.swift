import MetalKit
import simd

/// What the shaders are told each frame. Kept in step with `Uniforms` in Land3DShaders.metal.
struct Land3DUniforms {
    var matrix = matrix_identity_float4x4
    var sun = SIMD4<Float>(Land3D.sun, 0)
    var camera = SIMD4<Float>()
    var fog = SIMD4<Float>()
    var fogRange = SIMD4<Float>(900, 7000, 0.6, 0)
    var farU = SIMD4<Float>(), farV = SIMD4<Float>(), midU = SIMD4<Float>(), midV = SIMD4<Float>(), nearU = SIMD4<Float>(), nearV = SIMD4<Float>()
    var paper = SIMD4<Float>()
    var sky = SIMD4<Float>(), horizon = SIMD4<Float>()
    var skyRight = SIMD4<Float>(), skyUp = SIMD4<Float>(), skyForward = SIMD4<Float>()
}

/// The 3D view's colors for a theme: the map's paper past the photographed ground, and the hosted map's sky (`skyFor` in
/// cloud/src/client/relief.ts), whose horizon is the haze far ground and trees fade toward.
struct Land3DColors: Equatable {
    var paper: SIMD3<Float>
    var sky: SIMD3<Float>
    var horizon: SIMD3<Float>

    static func hex(_ text: String, fallback: SIMD3<Float> = SIMD3(0.89, 0.91, 0.84)) -> SIMD3<Float> {
        let digits = text.hasPrefix("#") ? String(text.dropFirst()) : text
        guard digits.count == 6, let value = UInt32(digits, radix: 16) else { return fallback }
        return SIMD3(Float(value >> 16 & 255), Float(value >> 8 & 255), Float(value & 255)) / 255
    }

    init(dark: Bool, paper: String?) {
        sky = Self.hex(dark ? "#1c211a" : "#f3f4ec")
        horizon = Self.hex(dark ? "#30372b" : "#e3e8d6")
        self.paper = paper.map { Self.hex($0) } ?? Self.hex(dark ? "#2a3026" : "#dfe6cc")
    }
}

/// What the last frame drew and how long the GPU took, as the hosted map's `window.mapTrees3d()` reports it.
struct Land3DStats: Equatable {
    var frames = 0
    var tilesDrawn = 0
    var lumpsDrawn = 0
    var trianglesDrawn = 0
    /// The GPU's time for a frame in milliseconds, smoothed, and the slowest since the stats were last reset.
    var gpuMs = 0.0
    var worstGpuMs = 0.0
    var buildSeconds = 0.0
    var strict = 1.0
    var lumps = 0
    var measured = 0
    var generic = 0
}

/// Draws the land: sky, ground, the trees' lumps and trunks, buildings, and the soft shadows multiplied into the ground, the
/// passes of `draw()` in cloud/src/client/trees3d.ts in the same order (plans/native-3d-plan.md).
@MainActor final class Land3DRenderer: NSObject, MTKViewDelegate {
    static let colorFormat = MTLPixelFormat.bgra8Unorm, depthFormat = MTLPixelFormat.depth32Float, samples = 4

    let device: MTLDevice
    private let queue: MTLCommandQueue
    private let sky, ground, lump, trunk, roof, shadow: MTLRenderPipelineState
    private let solidDepth, shadowDepth, skyDepth: MTLDepthStencilState
    private let sampler: MTLSamplerState
    private let loader: MTKTextureLoader

    private struct Mesh { var positions: MTLBuffer; var indices: MTLBuffer; var count: Int }
    private let lumpMeshes: [Mesh]
    private let trunkMesh, quadMesh: Mesh

    private var groundVertices, groundIndices: MTLBuffer?
    private var groundCount = 0
    private var lumpBuffer, trunkBuffer, roofVertices, roofIndices: MTLBuffer?
    private var roofCount = 0
    private var tiles: [TileRange] = []
    /// The ground's photographs, coarsest first: the whole land, the ground in view, the foreground.
    enum Look: Int, CaseIterable { case far, mid, near }
    private var looks: [Look: (map: MTLTexture, place: (u: SIMD4<Float>, v: SIMD4<Float>))] = [:]
    private let blank: MTLTexture

    var camera = Land3DCamera(target: .zero, distance: 1000)
    var leadingInset: CGFloat = 0
    var colors = Land3DColors(dark: false, paper: nil)
    /// How many more pixels a lump must cover before each step up in detail: 1 to start, more when frames run long
    /// (`Land3D.strictness`), so a slower GPU draws coarser trees rather than slower frames.
    private(set) var strict = 1.0
    private var framesSinceStrict = 0
    /// How grown the trees are, 0 to 1, for their arrival.
    var growth: Float = 1
    private(set) var stats = Land3DStats()
    var hasTrees: Bool { lumpBuffer != nil }
    var hasGroundLook: Bool { looks[.far] != nil }

    init?(device: MTLDevice) {
        guard let queue = device.makeCommandQueue(), let library = try? Land3DShaders.library(on: device) else { return nil }
        self.device = device
        self.queue = queue
        loader = MTKTextureLoader(device: device)

        func pipeline(_ vertex: String, _ fragment: String, _ layout: MTLVertexDescriptor? = nil, multiply: Bool = false) -> MTLRenderPipelineState? {
            let d = MTLRenderPipelineDescriptor()
            d.vertexFunction = library.makeFunction(name: vertex)
            d.fragmentFunction = library.makeFunction(name: fragment)
            d.vertexDescriptor = layout
            d.colorAttachments[0].pixelFormat = Self.colorFormat
            d.depthAttachmentPixelFormat = Self.depthFormat
            d.rasterSampleCount = Self.samples
            if multiply {
                // What's drawn is multiplied into what's there: a shadow darkens the ground under it.
                let c = d.colorAttachments[0]!
                c.isBlendingEnabled = true
                c.sourceRGBBlendFactor = .destinationColor; c.destinationRGBBlendFactor = .zero
                c.sourceAlphaBlendFactor = .zero; c.destinationAlphaBlendFactor = .one
            }
            return try? device.makeRenderPipelineState(descriptor: d)
        }
        /// A mesh's positions in buffer 0, then an instance record's fields in buffer 1.
        func instanced(stride: Int, _ fields: [(MTLVertexFormat, Int)]) -> MTLVertexDescriptor {
            let d = MTLVertexDescriptor()
            d.attributes[0].format = .float3; d.attributes[0].offset = 0; d.attributes[0].bufferIndex = 0
            d.layouts[0].stride = 12
            for (i, field) in fields.enumerated() {
                d.attributes[i + 1].format = field.0; d.attributes[i + 1].offset = field.1; d.attributes[i + 1].bufferIndex = 1
            }
            d.layouts[1].stride = stride; d.layouts[1].stepFunction = .perInstance; d.layouts[1].stepRate = 1
            return d
        }
        let lumpLayout = instanced(stride: Land3D.lumpBytes, [(.float3, 0), (.uchar4, 12), (.uchar4, 16), (.uchar4, 20), (.char3, 24)])
        let trunkLayout = instanced(stride: Land3D.trunkBytes, [(.float3, 0), (.uchar4, 12), (.char2, 16)])
        let roofLayout = MTLVertexDescriptor()
        roofLayout.attributes[0].format = .float3; roofLayout.attributes[0].offset = 0
        roofLayout.attributes[1].format = .char3Normalized; roofLayout.attributes[1].offset = 12
        roofLayout.attributes[2].format = .uchar3Normalized; roofLayout.attributes[2].offset = 16
        roofLayout.layouts[0].stride = 20

        guard let sky = pipeline("skyVertex", "skyFragment"), let ground = pipeline("groundVertex", "groundFragment"),
              let lump = pipeline("lumpVertex", "treesFragment", lumpLayout), let trunk = pipeline("trunkVertex", "treesFragment", trunkLayout),
              let roof = pipeline("roofVertex", "treesFragment", roofLayout), let shadow = pipeline("shadowVertex", "treesFragment", trunkLayout, multiply: true) else { return nil }
        (self.sky, self.ground, self.lump, self.trunk, self.roof, self.shadow) = (sky, ground, lump, trunk, roof, shadow)

        // The depth runs backward, 1 at the eye to 0 far off, which keeps far ground and the shadows lying on it apart.
        func depth(_ compare: MTLCompareFunction, write: Bool) -> MTLDepthStencilState? {
            let d = MTLDepthStencilDescriptor()
            d.depthCompareFunction = compare
            d.isDepthWriteEnabled = write
            return device.makeDepthStencilState(descriptor: d)
        }
        guard let solid = depth(.greaterEqual, write: true), let over = depth(.greaterEqual, write: false), let behind = depth(.always, write: false) else { return nil }
        (solidDepth, shadowDepth, skyDepth) = (solid, over, behind)

        let s = MTLSamplerDescriptor()
        s.minFilter = .linear; s.magFilter = .linear; s.mipFilter = .linear
        s.maxAnisotropy = 8
        s.sAddressMode = .clampToEdge; s.tAddressMode = .clampToEdge
        guard let sampler = device.makeSamplerState(descriptor: s) else { return nil }
        self.sampler = sampler
        let one = MTLTextureDescriptor.texture2DDescriptor(pixelFormat: .rgba8Unorm, width: 1, height: 1, mipmapped: false)
        guard let blank = device.makeTexture(descriptor: one) else { return nil }
        self.blank = blank

        func mesh(_ m: Land3DMesh) -> Mesh? {
            guard let positions = device.makeBuffer(bytes: m.positions, length: m.positions.count * 4, options: .storageModeShared),
                  let indices = device.makeBuffer(bytes: m.indices, length: m.indices.count * 2, options: .storageModeShared) else { return nil }
            return Mesh(positions: positions, indices: indices, count: m.indices.count)
        }
        let quad = Land3DMesh(positions: [-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0], indices: [0, 1, 2, 0, 2, 3])
        let spheres = [Land3D.octahedron(), Land3D.icosphere(0), Land3D.icosphere(1), Land3D.icosphere(2)].compactMap(mesh)
        guard spheres.count == 4, let trunkMesh = mesh(Land3D.cylinder()), let quadMesh = mesh(quad) else { return nil }
        (lumpMeshes, self.trunkMesh, self.quadMesh) = (spheres, trunkMesh, quadMesh)
        super.init()
    }

    // MARK: What's drawn

    func setGround(_ mesh: Land3DGround.Mesh) {
        groundVertices = device.makeBuffer(bytes: mesh.vertices, length: mesh.vertices.count * 4, options: .storageModeShared)
        groundIndices = device.makeBuffer(bytes: mesh.indices, length: mesh.indices.count * 4, options: .storageModeShared)
        groundCount = mesh.indices.count
    }

    func setTrees(_ built: TreesBuilt) {
        func buffer(_ data: Data) -> MTLBuffer? {
            data.isEmpty ? nil : data.withUnsafeBytes { device.makeBuffer(bytes: $0.baseAddress!, length: data.count, options: .storageModeShared) }
        }
        lumpBuffer = buffer(built.lumps)
        trunkBuffer = buffer(built.trunks)
        tiles = built.tiles
        roofVertices = buffer(built.roofVertices)
        roofIndices = built.roofIndices.isEmpty ? nil : device.makeBuffer(bytes: built.roofIndices, length: built.roofIndices.count * 4, options: .storageModeShared)
        roofCount = built.roofIndices.count
        stats.buildSeconds = built.buildSeconds
        stats.lumps = built.lumpCount
        stats.measured = built.measuredCount
        stats.generic = built.genericCount
    }

    /// Where a photograph lies in the local frame: its u and v from a place's east and north.
    private static func place(_ snapshot: Land3DSnapshot, in frame: Land3DFrame) -> (u: SIMD4<Float>, v: SIMD4<Float>) {
        (SIMD4(Float(frame.x[1] / snapshot.width), Float(frame.x[2] / snapshot.width), Float((frame.x[0] - snapshot.west) / snapshot.width), 1),
         SIMD4(Float(frame.y[1] / snapshot.height), Float(frame.y[2] / snapshot.height), Float((frame.y[0] - snapshot.north) / snapshot.height), 0))
    }

    /// One of the ground's photographs. `done` runs once it's on the GPU.
    func setLook(_ snapshot: Land3DSnapshot, _ look: Look, frame: Land3DFrame, done: @escaping @MainActor () -> Void) {
        let options: [MTKTextureLoader.Option: Any] = [.SRGB: false, .generateMipmaps: true, .textureStorageMode: MTLStorageMode.private.rawValue]
        let place = Self.place(snapshot, in: frame)
        loader.newTexture(cgImage: snapshot.image, options: options) { [weak self] texture, _ in
            Task { @MainActor in
                guard let self, let texture else { return }
                self.looks[look] = (texture, place)
                done()
            }
        }
    }

    /// Drops the sharper photographs, when what they show is out of date.
    func clearSharperLooks() { looks[.mid] = nil; looks[.near] = nil }

    func resetWorst() { stats.worstGpuMs = 0 }

    // MARK: A frame

    func mtkView(_ view: MTKView, drawableSizeWillChange size: CGSize) {}

    func draw(in view: MTKView) {
        let size = view.bounds.size
        guard size.width > 0, size.height > 0, let pass = view.currentRenderPassDescriptor, let drawable = view.currentDrawable,
              let commands = queue.makeCommandBuffer(), let encoder = commands.makeRenderCommandEncoder(descriptor: pass) else { return }
        let matrix = camera.matrix(size: size, leadingInset: leadingInset), eye = camera.eye
        var uniforms = Land3DUniforms()
        uniforms.matrix = simd_float4x4(matrix)
        uniforms.camera = SIMD4(SIMD3<Float>(eye), looks[.far] == nil ? 0 : 1)
        uniforms.fog = SIMD4(colors.horizon, 1)
        uniforms.paper = SIMD4(colors.paper, 1)
        uniforms.sky = SIMD4(colors.sky, 1)
        uniforms.horizon = SIMD4(colors.horizon, 1)
        if let far = looks[.far] { uniforms.farU = far.place.u; uniforms.farV = far.place.v }
        if let mid = looks[.mid] { uniforms.midU = mid.place.u; uniforms.midV = mid.place.v }
        if let near = looks[.near] { uniforms.nearU = near.place.u; uniforms.nearV = near.place.v }
        let reach = tan(Land3DCamera.fieldOfView / 2), aspect = Double(size.width / size.height)
        uniforms.skyRight = SIMD4(SIMD3<Float>(camera.right * (reach * aspect)), Float(leadingInset / size.width))
        uniforms.skyUp = SIMD4(SIMD3<Float>(camera.up * reach), 0)
        uniforms.skyForward = SIMD4(SIMD3<Float>(-camera.back), 0)

        let size4 = MemoryLayout<Land3DUniforms>.stride
        encoder.setVertexBytes(&uniforms, length: size4, index: 2)
        encoder.setFragmentBytes(&uniforms, length: size4, index: 2)
        encoder.setFragmentSamplerState(sampler, index: 0)
        encoder.setFrontFacing(.counterClockwise)

        // The sky behind everything.
        encoder.setCullMode(.none)
        encoder.setDepthStencilState(skyDepth)
        encoder.setRenderPipelineState(sky)
        encoder.drawPrimitives(type: .triangle, vertexStart: 0, vertexCount: 3)

        encoder.setDepthStencilState(solidDepth)
        encoder.setCullMode(.back)
        var triangles = 0.0
        if let groundVertices, let groundIndices {
            encoder.setRenderPipelineState(ground)
            encoder.setVertexBuffer(groundVertices, offset: 0, index: 0)
            // A texture slot can't be left empty, so one blank pixel stands in for a photograph that hasn't come.
            for look in Look.allCases { encoder.setFragmentTexture(looks[look]?.map ?? blank, index: look.rawValue) }
            encoder.drawIndexedPrimitives(type: .triangle, indexCount: groundCount, indexType: .uint32, indexBuffer: groundIndices, indexBufferOffset: 0)
            triangles += Double(groundCount / 3)
        }

        var lumpsDrawn = 0, tilesDrawn = 0
        if let lumpBuffer, let trunkBuffer {
            // Nearest tiles first, so the depth test spares the hidden ones' shading.
            var visible: [(tile: TileRange, distance: Double)] = []
            for tile in tiles where tile.lumps > 0 && Land3DCamera.inView(matrix, min: tile.min, max: tile.max) {
                let d = simd_max(simd_max(tile.min - eye, .zero), eye - tile.max)
                visible.append((tile, max(1, simd_length(d))))
            }
            visible.sort { $0.distance < $1.distance }
            let k = Land3DCamera.pixelsAtOneMeter(heightPixels: Double(view.drawableSize.height))
            let plans = visible.map { (tile: $0.tile, detail: Land3D.detailFor(pixels: 1.8 * k / $0.distance, strict: strict)) }
            tilesDrawn = plans.count

            encoder.setRenderPipelineState(lump)
            encoder.setVertexBuffer(lumpBuffer, offset: 0, index: 1)
            var inflate: Float = 0
            for (tile, detail) in plans {
                let want: Float = (detail.all ? 1 : 1.22) * growth
                if want != inflate { inflate = want; encoder.setVertexBytes(&inflate, length: 4, index: 3) }
                let n = detail.all ? tile.lumps : tile.majors
                guard n > 0 else { continue }
                let mesh = lumpMeshes[detail.mesh]
                encoder.setVertexBuffer(mesh.positions, offset: 0, index: 0)
                encoder.drawIndexedPrimitives(type: .triangle, indexCount: mesh.count, indexType: .uint16, indexBuffer: mesh.indices, indexBufferOffset: 0,
                                              instanceCount: n, baseVertex: 0, baseInstance: tile.lumpStart)
                lumpsDrawn += n
                triangles += Double(n * mesh.count / 3)
            }

            encoder.setRenderPipelineState(trunk)
            encoder.setVertexBuffer(trunkMesh.positions, offset: 0, index: 0)
            encoder.setVertexBuffer(trunkBuffer, offset: 0, index: 1)
            for (tile, detail) in plans where detail.trunks && tile.trunks > 0 && growth >= 1 {
                encoder.drawIndexedPrimitives(type: .triangle, indexCount: trunkMesh.count, indexType: .uint16, indexBuffer: trunkMesh.indices, indexBufferOffset: 0,
                                              instanceCount: tile.trunks, baseVertex: 0, baseInstance: tile.trunkStart)
                triangles += Double(tile.trunks * trunkMesh.count / 3)
            }

            // The buildings: walls and roofs in one mesh, both sides of each face.
            if let roofVertices, let roofIndices {
                encoder.setRenderPipelineState(roof)
                encoder.setCullMode(.none)
                encoder.setVertexBuffer(roofVertices, offset: 0, index: 0)
                encoder.drawIndexedPrimitives(type: .triangle, indexCount: roofCount, indexType: .uint32, indexBuffer: roofIndices, indexBufferOffset: 0)
                triangles += Double(roofCount / 3)
            }

            // The shadows last, so the depth test spares the ground hidden behind crowns and buildings. Multiplied into the ground;
            // nothing written to depth.
            encoder.setRenderPipelineState(shadow)
            encoder.setDepthStencilState(shadowDepth)
            encoder.setCullMode(.none)
            encoder.setVertexBuffer(quadMesh.positions, offset: 0, index: 0)
            encoder.setVertexBuffer(trunkBuffer, offset: 0, index: 1)
            for (tile, detail) in plans where detail.shadows && tile.trunks > 0 && growth >= 1 {
                encoder.drawIndexedPrimitives(type: .triangle, indexCount: quadMesh.count, indexType: .uint16, indexBuffer: quadMesh.indices, indexBufferOffset: 0,
                                              instanceCount: tile.trunks, baseVertex: 0, baseInstance: tile.trunkStart)
                triangles += Double(tile.trunks * 2)
            }
        }
        encoder.endEncoding()
        commands.present(drawable)
        commands.addCompletedHandler { [weak self] done in
            let ms = (done.gpuEndTime - done.gpuStartTime) * 1000
            Task { @MainActor in
                guard let self, ms > 0 else { return }
                self.stats.gpuMs = self.stats.gpuMs == 0 ? ms : self.stats.gpuMs * 0.9 + ms * 0.1
                self.stats.worstGpuMs = max(self.stats.worstGpuMs, ms)
                // Looked at every dozen frames, so one step's effect is seen before the next.
                self.framesSinceStrict += 1
                if self.framesSinceStrict >= 12 {
                    let next = Land3D.strictness(self.strict, gpuMs: self.stats.gpuMs)
                    if next != self.strict { self.strict = next; self.framesSinceStrict = 0 }
                }
                self.stats.strict = self.strict
            }
        }
        commands.commit()
        stats.frames += 1
        stats.tilesDrawn = tilesDrawn
        stats.lumpsDrawn = lumpsDrawn
        stats.trianglesDrawn = Int(triangles)
    }
}

extension simd_float4x4 {
    init(_ m: simd_double4x4) {
        self.init(columns: (SIMD4<Float>(m.columns.0), SIMD4<Float>(m.columns.1), SIMD4<Float>(m.columns.2), SIMD4<Float>(m.columns.3)))
    }
}
