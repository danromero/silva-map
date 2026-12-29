import XCTest
import Metal
import simd
@testable import Silva

/// The 3D view's port of the hosted map's trees (Land3DData.swift from cloud/src/client/trees3d.ts): the cases of
/// cloud/test/trees3d.test.ts again, and what the two build from the real files compared through
/// cloud/test/shared/trees3d-build-land.json, which scripts/trees3d_cases.mjs writes from the web's code.
final class Land3DDataTests: XCTestCase {
    private var package: MapPackage {
        get throws { try HomeMap.packageWithTrees() }
    }

    private enum Field { case u8(Int), u16(Int), i16(Int) }

    /// Little-endian bytes from a list of fields.
    private func pack(_ fields: [Field]) -> Data {
        var data = Data()
        for field in fields {
            switch field {
            case let .u8(v): data.append(UInt8(v))
            case let .u16(v): withUnsafeBytes(of: UInt16(v).littleEndian) { data.append(contentsOf: $0) }
            case let .i16(v): withUnsafeBytes(of: Int16(v).littleEndian) { data.append(contentsOf: $0) }
            }
        }
        return data
    }

    private func lump(_ east: Double, _ north: Double, _ up: Double, _ r: Double, rgb: (Double, Double, Double) = (90, 120, 60), kind: Int = 0) -> Lump {
        Lump(east: east, north: north, up: up, rx: r, ry: r, rz: r, turn: 0, r: rgb.0, g: rgb.1, b: rgb.2, kind: kind, ao: 1)
    }

    // MARK: The frame

    func testTheFramePutsTheBoxsCornersWhereTheIndexHasThem() throws {
        let package = try package  // Outside XCTUnwrap, which reports a skip as a failure.
        let index = try XCTUnwrap(Land3D.index(in: package)), frame = index.frame
        struct Corners: Decodable { struct Box: Decodable { let southwest, northeast: [Double] }; let corners_lnglat: Box }
        let corners = try JSONDecoder().decode(Corners.self, from: Data(contentsOf: try XCTUnwrap(package.url("trees3d-index.json")))).corners_lnglat
        let sw = frame.localOf(longitude: corners.southwest[0], latitude: corners.southwest[1])
        let ne = frame.localOf(longitude: corners.northeast[0], latitude: corners.northeast[1])
        XCTAssertLessThan(hypot(sw.0, sw.1), 0.5)
        XCTAssertLessThan(hypot(ne.0 - index.span.0, ne.1 - index.span.1), 0.5)
        for (east, north) in [(0.0, 0.0), (1200.5, 30), (1920, 1960), (-40, 4000)] {
            let (mx, my) = frame.toMercator(east, north), back = frame.fromMercator(mx, my)
            XCTAssertEqual(back.0, east, accuracy: 1e-4)
            XCTAssertEqual(back.1, north, accuracy: 1e-4)
        }
        let (lng, lat) = frame.lngLat(east: sw.0, north: sw.1)
        XCTAssertEqual(lng, corners.southwest[0], accuracy: 1e-9)
        XCTAssertEqual(lat, corners.southwest[1], accuracy: 1e-9)
    }

    func testAFrameOfItsOwnForAMapWithoutTreesCountsMetersEastAndNorth() {
        let frame = Land3DFrame(originLongitude: -92.14, latitude: 36.75)
        let east = frame.localOf(longitude: -92.14 + 0.001, latitude: 36.75), north = frame.localOf(longitude: -92.14, latitude: 36.75 + 0.001)
        XCTAssertEqual(east.0, 0.001 * 111_320 * cos(36.75 * .pi / 180), accuracy: 0.5)
        XCTAssertEqual(east.1, 0, accuracy: 1e-6)
        XCTAssertEqual(north.1, 111.2, accuracy: 0.5)
    }

    // MARK: The ground's heights, as cloud/src/client/heights.ts reads them

    func testTheGroundIsReadBetweenCellsAndEasesToItsRimPastTheEdge() throws {
        let info = HeightGrid.Info(west: 0, south: 0, east: 0.002, north: 0.002, rows: 2, cols: 2)
        let grid = try XCTUnwrap(HeightGrid(info: info, bytes: pack([.u16(1000), .u16(2000), .u16(65535), .u16(4000)])))
        XCTAssertEqual(grid.meters, [100, 200, 100, 400], "A cell with no reading takes the lowest")
        XCTAssertEqual(grid.rim, 200)
        XCTAssertEqual(grid.heightAt(longitude: 0.0005, latitude: 0.0015), 100, accuracy: 1e-6)
        XCTAssertEqual(grid.heightAt(longitude: 0.001, latitude: 0.0015), 150, accuracy: 1e-6)
        XCTAssertEqual(grid.heightAt(longitude: 0.001, latitude: 0.001), 200, accuracy: 1e-6)
        // Far past the edge the ground is at the rim; just past it, still near the edge's own height.
        XCTAssertEqual(grid.heightAt(longitude: 1, latitude: 0.0015), 200, accuracy: 1e-3)
        XCTAssertEqual(grid.heightAt(longitude: 0.0015 + 0.0001, latitude: 0.0005), 400, accuracy: 15)
        XCTAssertNil(HeightGrid(info: info, bytes: Data(count: 6)), "A file of the wrong size isn't used")
    }

    // MARK: The files

    func testReadsAMeasuredTree() {
        let head: [Field] = [.u16(65535), .u16(0), .u16(2150), .u16(400), .u8(30), .u8(1), .u8(1), .u8(1), .u8(0), .u8(0), .u8(0), .u8(0)]
        let one: [Field] = [.u16(32768), .u16(65535), .u16(1234), .u8(40), .u8(20), .u8(10), .u8(64), .u8(10), .u8(200), .u8(30), .u8(1), .u8(255), .u8(0)]
        let trees = Land3D.decodeMeasured(pack(head + one), span: (1920, 1960))
        XCTAssertEqual(trees.count, 1)
        let tree = trees[0]
        XCTAssertEqual([tree.east, tree.north, tree.height, tree.trunkTop, tree.trunkRadius], [1920, 0, 21.5, 4, 0.3])
        XCTAssertEqual(tree.majors, 1)
        XCTAssertTrue(tree.conifer)
        XCTAssertEqual(tree.lumps.count, 1)
        let l = tree.lumps[0]
        XCTAssertEqual(l.east, 960.01, accuracy: 0.1)
        XCTAssertEqual([l.north, l.up], [1960, 12.34])
        XCTAssertEqual(l.rx, 2, accuracy: 1e-9); XCTAssertEqual(l.ry, 1, accuracy: 1e-9); XCTAssertEqual(l.rz, 0.5, accuracy: 1e-9)
        XCTAssertEqual(l.turn, .pi / 2, accuracy: 1e-9)
        XCTAssertEqual([l.r, l.g, l.b], [10, 200, 30])
        XCTAssertEqual(l.kind, 1)
        XCTAssertEqual(l.ao, 1)
    }

    func testReadsTheTemplateCrownsNorthFlippedFromTheFilesSouth() {
        let templates = TreesIndex.Templates(file: "", scale: 10000, radius_scale: 500, list: [
            TreesIndex.Template(group: "conifer", lumps: 1, majors: 1, radius: 0.3, base: 0.2), TreesIndex.Template(group: "red", lumps: 1, majors: 1, radius: 0.4, base: 0.1)])
        func record(_ e: Int, _ u: Int, _ s: Int) -> [Field] {
            [.i16(e), .i16(u), .i16(s), .u8(50), .u8(100), .u8(25), .u8(0), .u8(1), .u8(2), .u8(3), .u8(0), .u8(128), .u8(0)]
        }
        let crowns = Land3D.decodeTemplates(pack(record(-5000, 10000, 2500) + record(0, 0, -10000)), templates)
        XCTAssertEqual(crowns.map(\.count), [1, 1])
        let a = crowns[0][0]
        XCTAssertEqual([a.east, a.up, a.north], [-0.5, 1, -0.25])
        XCTAssertEqual([a.rx, a.ry, a.rz], [0.1, 0.2, 0.05])
        XCTAssertEqual([a.r, a.g, a.b], [1, 2, 3])
        XCTAssertEqual(crowns[1][0].north, 1)
    }

    func testReadsAGenericTree() {
        let trees = Land3D.decodeGeneric(pack([.u16(65535), .u16(0), .u8(100), .u8(35), .u8(7), .u8(128), .u8(255)]), span: (1920, 1960))
        XCTAssertEqual(trees.count, 1)
        XCTAssertEqual([trees[0].east, trees[0].north, trees[0].height, trees[0].crown], [1920, 0, 25, 3.5])
        XCTAssertEqual(trees[0].template, 7)
        XCTAssertEqual(trees[0].turn, .pi, accuracy: 1e-9)
        XCTAssertEqual(trees[0].tint, 1.06, accuracy: 1e-9)
    }

    func testAGenericTreesBorrowedCrownIsTurnedWidenedRaisedAndTinted() {
        let tree = GenericTree(east: 100, north: 200, height: 20, crown: 4, template: 0, turn: .pi / 2, tint: 1.1)
        XCTAssertEqual(Land3D.crownScale(crown: 4, height: 20, templateRadius: 0.2), 1, accuracy: 1e-9)
        XCTAssertEqual(Land3D.crownScale(crown: 40, height: 20, templateRadius: 0.2), 1.8)
        XCTAssertEqual(Land3D.crownScale(crown: 0.1, height: 20, templateRadius: 0.2), 0.6)
        let placed = Land3D.placeTemplate(tree, [lump(0.1, 0, 0.5, 0.05, rgb: (100, 200, 250))], templateRadius: 0.2, ground: 50)[0]
        XCTAssertEqual(placed.east, 100, accuracy: 1e-9)
        XCTAssertEqual(placed.north, 202, accuracy: 1e-9)
        XCTAssertEqual(placed.up, 60)
        XCTAssertEqual(placed.rx, 1, accuracy: 1e-9); XCTAssertEqual(placed.rz, 1, accuracy: 1e-9)
        XCTAssertEqual(placed.turn, .pi / 2, accuracy: 1e-9)
        XCTAssertEqual([placed.r.rounded(), placed.g.rounded(), placed.b.rounded()], [110, 220, 255])
    }

    // MARK: The colors

    private func hue(_ rgb: (UInt8, UInt8, UInt8)) -> (Double, Double, Double) { Land3D.toHsv(Double(rgb.0) / 255, Double(rgb.1) / 255, Double(rgb.2) / 255) }

    func testColorsTurnToHueSaturationAndValueAndBack() {
        for rgb in [(0.2, 0.5, 0.1), (0.9, 0.3, 0.1), (0.5, 0.5, 0.5), (0.1, 0.2, 0.8)] {
            let hsv = Land3D.toHsv(rgb.0, rgb.1, rgb.2), back = Land3D.fromHsv(hsv.0, hsv.1, hsv.2)
            XCTAssertEqual(back.0, rgb.0, accuracy: 1e-9); XCTAssertEqual(back.1, rgb.1, accuracy: 1e-9); XCTAssertEqual(back.2, rgb.2, accuracy: 1e-9)
        }
    }

    func testThePhotosGreensAreMadeLushAutumnKeptAndConifersDeeper() {
        for photo in [(110.0, 112.0, 70.0), (128, 128, 126), (70, 80, 40)] {
            let (h, s, _) = hue(Land3D.grade(photo.0, photo.1, photo.2, kind: 0, seed: 0.5))
            XCTAssertGreaterThan(h, 0.22); XCTAssertLessThan(h, 0.33); XCTAssertGreaterThanOrEqual(s, 0.41)
        }
        let autumn = hue(Land3D.grade(200, 90, 30, kind: 0, seed: 0.5))
        XCTAssertLessThan(autumn.0, 0.1); XCTAssertGreaterThan(autumn.1, 0.55)
        let conifer = hue(Land3D.grade(150, 140, 60, kind: 1, seed: 0.5))
        XCTAssertEqual(conifer.0, 0.36, accuracy: 0.01); XCTAssertEqual(conifer.1, 0.42, accuracy: 0.1); XCTAssertLessThan(conifer.2, 0.6)
    }

    // MARK: The instances the GPU draws

    func testTheInstancesAreSortedIntoTilesStoodOnTheGroundAndGivenTheirShadows() {
        let ground = { (east: Double, _: Double) in east * 0.1 }
        let measured = [
            MeasuredTree(east: 10, north: 10, height: 12, trunkTop: 3, trunkRadius: 0.2, conifer: false, majors: 1, lumps: [lump(10, 10, 9, 3), lump(12, 10, 8, 1.5), lump(9, 11, 7, 1)]),
            MeasuredTree(east: 200, north: 10, height: 15, trunkTop: 4, trunkRadius: 0.25, conifer: true, majors: 2,
                         lumps: [lump(200, 10, 6, 2, rgb: (90, 100, 50), kind: 1), lump(200, 10, 14, 0.5, rgb: (90, 100, 50), kind: 2)]),
        ]
        let generic = [GenericTree(east: 15, north: 20, height: 10, crown: 2, template: 0, turn: 0, tint: 1)]
        let templates = [[lump(0, 0, 0.8, 0.1), lump(0.05, 0, 0.6, 0.08)]]
        let built = Land3D.buildInstances(span: (320, 160), measured: measured, generic: generic, templates: templates,
                                          info: [TreesIndex.Template(group: "green", lumps: 2, majors: 1, radius: 0.2, base: 0.3)], ground: ground)
        func float(_ data: Data, _ offset: Int) -> Float { data.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: offset, as: Float.self) } }
        func signed(_ data: Data, _ offset: Int) -> Int { Int(Int8(bitPattern: data[offset])) }
        XCTAssertEqual(built.columns, 2)
        XCTAssertEqual(built.tiles.count, 2)
        let west = built.tiles[0], east = built.tiles[1]
        XCTAssertEqual([west.lumps, west.majors, west.trunks], [5, 2, 2])
        XCTAssertEqual([east.lumps, east.majors, east.trunks, east.lumpStart], [2, 2, 1, 5])
        // The west tile's two majors are the measured tree's body and the generic tree's first lump, then the rest.
        let radii = (0..<5).map { Double(built.lumps[$0 * Land3D.lumpBytes + 12]) * 0.05 }
        XCTAssertEqual(radii[0], 3 * Land3D.swell, accuracy: 0.05)
        XCTAssertEqual(float(built.lumps, Land3D.lumpBytes), 15)
        XCTAssertTrue(radii[2...].allSatisfy { $0 < 3 })
        // Each lump stands on the ground, graded, with its offset from its crown's middle.
        XCTAssertEqual(float(built.lumps, 8), Float(ground(10, 0) + 9), accuracy: 1e-4)
        XCTAssertGreaterThan(hue((built.lumps[16], built.lumps[17], built.lumps[18])).0, 0.22)
        XCTAssertLessThan(Double(abs(signed(built.lumps, 24))) * 0.25, 1)
        XCTAssertGreaterThan(signed(built.lumps, 26), 0)
        // Each tile is bounded around its lumps with room for swelling.
        XCTAssertLessThan(west.min.x, 10 - 3 * Land3D.swell)
        XCTAssertGreaterThan(west.max.z, ground(10, 0) + 9 + 3 * Land3D.swell)
        // Each trunk has its crown's reach and the ground's slope, for its shadow: 0.1 m a meter east is 0.2 m over two meters.
        XCTAssertEqual(built.trunks.count, 3 * Land3D.trunkBytes)
        XCTAssertEqual(float(built.trunks, 8), Float(ground(10, 0)), accuracy: 1e-5)
        XCTAssertEqual(built.trunks[12], 20)
        XCTAssertGreaterThan(Double(built.trunks[14]) * 0.1, 3)
        XCTAssertEqual(signed(built.trunks, 16), 10)
        XCTAssertEqual(signed(built.trunks, 17), 0)
    }

    func testDetailStepsFromFineSpheresNearToBigLumpsOnOctahedraFar() {
        XCTAssertEqual(Land3D.detailFor(pixels: 100), Land3DDetail(mesh: 3, all: true, trunks: true, shadows: true))
        XCTAssertEqual(Land3D.detailFor(pixels: 20), Land3DDetail(mesh: 2, all: true, trunks: true, shadows: true))
        XCTAssertEqual(Land3D.detailFor(pixels: 5), Land3DDetail(mesh: 1, all: true, trunks: false, shadows: true))
        XCTAssertEqual(Land3D.detailFor(pixels: 3), Land3DDetail(mesh: 1, all: false, trunks: false, shadows: true))
        XCTAssertEqual(Land3D.detailFor(pixels: 1), Land3DDetail(mesh: 0, all: false, trunks: false, shadows: false))
        XCTAssertEqual(Land3D.detailFor(pixels: 50, strict: 1.6).mesh, 2)
        XCTAssertFalse(Land3D.detailFor(pixels: 5, strict: 1.6).all)
        XCTAssertEqual(Land3D.tileMeters, 160)
    }

    func testLongFramesMakeTheTreesCoarserAndShortOnesFinerAgain() {
        XCTAssertEqual(Land3D.strictness(1, gpuMs: 6), 1, "Within the budget, nothing changes")
        XCTAssertEqual(Land3D.strictness(1, gpuMs: 11), 1.15, accuracy: 1e-9)
        XCTAssertEqual(Land3D.strictness(2.9, gpuMs: 30), Land3D.strictest)
        XCTAssertEqual(Land3D.strictness(1.15, gpuMs: 3), 1.15 / 1.1, accuracy: 1e-9)
        XCTAssertEqual(Land3D.strictness(1.05, gpuMs: 3), 1, "Never finer than the hosted map draws")
        XCTAssertEqual(Land3D.strictness(1.5, gpuMs: 6), 1.5, "Between half the budget and all of it, it holds")
    }

    func testTheMeshesHaveTheirFacesOutTheSameWayRound() {
        let meshes = [Land3D.octahedron(), Land3D.icosphere(0), Land3D.icosphere(1), Land3D.icosphere(2)]
        XCTAssertEqual(meshes.map { [$0.positions.count / 3, $0.indices.count / 3] }, [[6, 8], [12, 20], [42, 80], [162, 320]])
        for mesh in meshes {
            for i in stride(from: 0, to: mesh.indices.count, by: 3) {
                let corner = { (k: Int) -> SIMD3<Float> in
                    let at = Int(mesh.indices[i + k]) * 3
                    return SIMD3(mesh.positions[at], mesh.positions[at + 1], mesh.positions[at + 2])
                }
                let a = corner(0), b = corner(1), c = corner(2)
                XCTAssertGreaterThan(simd_dot(simd_cross(b - a, c - a), a + b + c), 0)
            }
        }
    }

    func testRoofsAreRaisedToTheGroundAtEachBuildingsMiddle() {
        var bytes = Data(count: 3 * 20 + 12)
        bytes.withUnsafeMutableBytes { raw in
            for i in 0..<3 { raw.storeBytes(of: Float(i), toByteOffset: i * 20 + 8, as: Float.self) }
            for (i, value) in [UInt32(0), 1, 2].enumerated() { raw.storeBytes(of: value.littleEndian, toByteOffset: 60 + i * 4, as: UInt32.self) }
        }
        let roofs = TreesIndex.Roofs(file: "", vertex_bytes: 20, vertices: 3, triangles: 1, buildings: [
            TreesIndex.Building(name: "House", middle: [10, 0], vertices: 1), TreesIndex.Building(name: "Barn", middle: [20, 0], vertices: 2)])
        let mesh = Land3D.roofMesh(bytes, roofs) { east, _ in east * 10 }
        let up = (0..<3).map { i in mesh.vertices.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: i * 20 + 8, as: Float.self) } }
        XCTAssertEqual(up, [100, 201, 202])
        XCTAssertEqual(mesh.indices, [0, 1, 2])
    }

    // MARK: The woods along a trail

    func testTheWoodsStandBackFromATrail() {
        let near = Land3D.nearLines([[(0, -50), (0, 50)], [(100, 0), (200, 0)]], reach: 20)
        XCTAssertEqual(near(5, 0), 5, accuracy: 1e-6)
        XCTAssertEqual(near(150, 12), 12, accuracy: 1e-6)
        XCTAssertEqual(near(50, 0), .infinity)

        let by = Land3D.nearLines([[(0, -50), (0, 50)]], reach: 30)
        let wide = { (east: Double, north: Double) in Lump(east: east, north: north, up: 10, rx: 3, ry: 3, rz: 3, turn: 0, r: 0.2, g: 0.4, b: 0.2, kind: 0, ao: 1) }
        let measured = [
            MeasuredTree(east: 9, north: 0, height: 20, trunkTop: 4, trunkRadius: 0.3, conifer: false, majors: 2, lumps: [wide(4, 0), wide(12, 0), wide(9, 3)]),
            MeasuredTree(east: 2, north: 10, height: 20, trunkTop: 4, trunkRadius: 0.3, conifer: false, majors: 1, lumps: [wide(9, 10)]),
            MeasuredTree(east: 25, north: 0, height: 20, trunkTop: 4, trunkRadius: 0.3, conifer: true, majors: 1, lumps: [wide(25, 0)]),
        ]
        let generic = { (east: Double, crown: Double) in GenericTree(east: east, north: 0, height: 20, crown: crown, template: 0, turn: 0, tint: 0) }
        let cleared = Land3D.clearTrails(measured: measured, generic: [generic(8, 6), generic(10, 6)], near: by, width: 6)
        XCTAssertEqual(cleared.measured.map { $0.lumps.map(\.east) }, [[12, 9], [25]])
        XCTAssertEqual(cleared.measured[0].majors, 1)
        XCTAssertEqual(cleared.generic.map(\.east), [10])
    }

    // MARK: The real files, against the hosted map's own build

    private struct Cases: Decodable {
        struct Counts: Decodable { let measured, generic, lumps: Int }
        struct Sums: Decodable { let floats: [Double]; let bytes: [Double] }
        struct Roofs: Decodable { let vertices, indices: Int; let up: Double }
        struct Build: Decodable { let counts: Counts; let tiles: [[Int]]; let lumps: Sums; let trunks: Sums; let roofs: Roofs }
        let revision: String
        let trails: Int
        let clearing_m: Double
        let whole, cleared: Build
    }

    /// The same sums scripts/trees3d_cases.mjs takes: the three floats each record starts with, then each byte after them.
    private func sums(_ data: Data, size: Int) -> (floats: [Double], bytes: [Double]) {
        var floats = [0.0, 0, 0], bytes = [Double](repeating: 0, count: size - 12)
        data.withUnsafeBytes { raw in
            for i in 0..<(data.count / size) {
                for k in 0..<3 { floats[k] += Double(raw.loadUnaligned(fromByteOffset: i * size + k * 4, as: Float.self)) }
                for k in 12..<size { bytes[k - 12] += Double(raw[i * size + k]) }
            }
        }
        return (floats, bytes)
    }

    private func check(_ built: TreesBuilt, against expected: Cases.Build, _ name: String) {
        XCTAssertEqual([built.measuredCount, built.genericCount, built.lumpCount], [expected.counts.measured, expected.counts.generic, expected.counts.lumps], name)
        XCTAssertEqual(built.tiles.map { [$0.lumps, $0.majors, $0.trunks] }, expected.tiles, "\(name): each tile's share")
        // The two builds round through different math libraries, so a lump in a hundred thousand may land a step apart.
        for (ours, theirs, size, what) in [(built.lumps, expected.lumps, Land3D.lumpBytes, "lumps"), (built.trunks, expected.trunks, Land3D.trunkBytes, "trunks")] {
            let got = sums(ours, size: size)
            for k in 0..<3 { XCTAssertEqual(got.floats[k], theirs.floats[k], accuracy: max(1, abs(theirs.floats[k]) * 1e-6), "\(name): \(what)' place \(k)") }
            for k in got.bytes.indices { XCTAssertEqual(got.bytes[k], theirs.bytes[k], accuracy: max(8, theirs.bytes[k] * 2e-5), "\(name): \(what)' byte \(k + 12)") }
        }
        XCTAssertEqual(built.roofVertices.count / 20, expected.roofs.vertices, name)
        XCTAssertEqual(built.roofIndices.count, expected.roofs.indices, name)
        let up = (0..<expected.roofs.vertices).reduce(0.0) { sum, i in sum + Double(built.roofVertices.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: i * 20 + 8, as: Float.self) }) }
        XCTAssertEqual(up, expected.roofs.up, accuracy: abs(expected.roofs.up) * 1e-6, "\(name): the buildings stand on the same ground")
    }

    func testThePackagesTreesBuildAsTheHostedMapBuildsThem() throws {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("../../cloud/test/shared/trees3d-build-land.json").standardizedFileURL
        let package = try package  // First, so a repository without a map skips before it looks for that map's cases.
        let cases = try JSONDecoder().decode(Cases.self, from: Data(contentsOf: url))
        let revision = try String(contentsOf: package.folder.appendingPathComponent("revision.txt"), encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines)
        XCTAssertEqual(revision, cases.revision, "Run node scripts/trees3d_cases.mjs after a new map package")
        let index = try XCTUnwrap(Land3D.index(in: package)), grid = try XCTUnwrap(HeightGrid(package: package))
        let files = try XCTUnwrap(Land3D.files(in: package, index: index))
        let trails = TrailCatalog(package: package).trails.filter { !$0.isPotential }.map { $0.line.map { (longitude: $0.longitude, latitude: $0.latitude) } }
        XCTAssertEqual(trails.count, cases.trails)
        XCTAssertEqual(Land3D.trailClearingMeters, cases.clearing_m)
        check(Land3D.buildTrees(index: index, grid: grid, files: files), against: cases.whole, "no trails cleared")
        let cleared = Land3D.buildTrees(index: index, grid: grid, files: files, trails: trails)
        check(cleared, against: cases.cleared, "trails cleared")
        // Every record a tile claims is inside the buffers the GPU is handed.
        XCTAssertEqual(cleared.tiles.reduce(0) { $0 + $1.lumps } * Land3D.lumpBytes, cleared.lumps.count)
        XCTAssertEqual(cleared.tiles.reduce(0) { $0 + $1.trunks } * Land3D.trunkBytes, cleared.trunks.count)
        XCTAssertTrue(cleared.tiles.allSatisfy { $0.majors <= $0.lumps })
    }

    // MARK: The ground

    func testTheGroundsMeshCoversTheGridAndRunsOutPastIt() throws {
        let info = HeightGrid.Info(west: -91.94, south: 36.08, east: -91.93, north: 36.09, rows: 3, cols: 4)
        let grid = try XCTUnwrap(HeightGrid(info: info, bytes: pack((0..<12).map { .u16(1000 + $0 * 10) })))
        let frame = Land3DFrame(originLongitude: -91.935, latitude: 36.085)
        let mesh = Land3DGround.mesh(grid: grid, frame: frame, rings: 2)
        XCTAssertEqual(Land3DGround.gridLines(4, rings: 2), [-3, -1, 0, 1, 2, 3, 4, 6])
        XCTAssertEqual(mesh.vertices.count, 8 * 7 * 3)
        XCTAssertEqual(mesh.indices.count, 7 * 6 * 6)
        // The grid's first cell, steepened as drawn, and every triangle counterclockwise from above.
        let first = (2 * 8 + 2) * 3
        XCTAssertEqual(mesh.vertices[first + 2], Float(100 * HeightGrid.exaggeration), accuracy: 1e-3)
        for i in stride(from: 0, to: mesh.indices.count, by: 3) {
            let p = (0..<3).map { k -> SIMD2<Float> in let at = Int(mesh.indices[i + k]) * 3; return SIMD2(mesh.vertices[at], mesh.vertices[at + 1]) }
            let (u, v) = (p[1] - p[0], p[2] - p[0])
            XCTAssertGreaterThan(u.x * v.y - u.y * v.x, 0)
        }
    }

    func testTheGroundsStyleDropsNamesFlatTreesAndWhatsSwitchedOffAndWearsLookB() throws {
        let style: [String: Any] = ["version": 8, "sources": ["terrain": ["type": "image"], "hillshade": ["type": "image"], "trails": ["type": "geojson"], "scenery": ["type": "geojson"], "places": ["type": "geojson"]],
            "layers": [
                ["id": "background", "type": "background", "paint": ["background-color": "#dfe6cc"]],
                ["id": "terrain", "type": "raster", "source": "terrain"],
                ["id": "hillshade", "type": "raster", "source": "hillshade", "layout": ["visibility": "none"]],
                ["id": "scenery-crowns", "type": "circle", "source": "scenery"],
                ["id": "scenery-trees", "type": "symbol", "source": "scenery"],
                ["id": "trail-halo", "type": "line", "source": "trails", "paint": ["line-color": "#fffef9", "line-opacity": 0.9]],
                ["id": "trail", "type": "line", "source": "trails", "paint": ["line-color": "#352e27"]],
                ["id": "names", "type": "symbol", "source": "places"],
            ]]
        let data = try JSONSerialization.data(withJSONObject: style)
        func made(_ visibility: [String: Bool], trees: Bool, washes: [Land3DGround.Wash] = []) throws -> (layers: [[String: Any]], sources: [String: Any]) {
            let out = try XCTUnwrap(Land3DGround.groundStyle(data, visibility: visibility, dark: false, trees: trees, washes: washes))
            let root = try XCTUnwrap(JSONSerialization.jsonObject(with: out) as? [String: Any])
            return (try XCTUnwrap(root["layers"] as? [[String: Any]]), try XCTUnwrap(root["sources"] as? [String: Any]))
        }
        let ids = { (layers: [[String: Any]]) in layers.compactMap { $0["id"] as? String } }
        let plain = try made([:], trees: true)
        XCTAssertEqual(ids(plain.layers), ["background", "terrain", "trail-halo", "trail"], "No symbols, no flat trees, nothing hidden")
        XCTAssertEqual(plain.sources.keys.sorted(), ["terrain", "trails"], "A source nothing draws would stall the photograph")
        let lane = try XCTUnwrap(plain.layers[2]["paint"] as? [String: Any])
        XCTAssertEqual(lane["line-color"] as? String, "#ece3c8")
        XCTAssertEqual(lane["line-opacity"] as? Double, 0.9, "The rest of a trail's paint stays")
        XCTAssertEqual((plain.layers[3]["paint"] as? [String: Any])?["line-color"] as? String, "#5b4a36")
        // Without 3D trees the flat ones stay; a switch turns a layer on or off.
        let switched = try made(["hillshade": true, "terrain": false], trees: false,
                                washes: [Land3DGround.Wash(id: "app-tractor-slope", url: URL(fileURLWithPath: "/tmp/slope.png"), west: 0, south: 0, east: 1, north: 1, below: "trail-halo")])
        XCTAssertEqual(ids(switched.layers), ["background", "hillshade", "scenery-crowns", "app-tractor-slope", "trail-halo", "trail"])
        XCTAssertEqual(switched.sources.keys.sorted(), ["app-tractor-slope", "hillshade", "scenery", "trails"])
        XCTAssertEqual(Land3DGround.backgroundColor(data), "#dfe6cc")
        XCTAssertEqual((Land3DGround.trailPaint(dark: true)["trail-halo"]?["line-color"]) as? String, "#5c5240")
    }

    func testTheGroundsLakeIsASolidColor() throws {
        let style: [String: Any] = ["version": 8, "sources": ["site": ["type": "geojson"]], "layers": [
            ["id": "background", "type": "background", "paint": ["background-color": "#dfe6cc"]],
            ["id": "site-pond", "type": "fill", "source": "site", "paint": ["fill-color": "#36b9dc", "fill-opacity": 0.5, "fill-outline-color": "#36b9dc"]],
        ]]
        let made = try XCTUnwrap(Land3DGround.groundStyle(try JSONSerialization.data(withJSONObject: style), visibility: [:], dark: false, trees: true))
        let layers = try XCTUnwrap((JSONSerialization.jsonObject(with: made) as? [String: Any])?["layers"] as? [[String: Any]])
        let paint = try XCTUnwrap(layers[1]["paint"] as? [String: Any])
        XCTAssertEqual(paint["fill-color"] as? String, "#8bd0d4", "Halfway between the water and the ground")
        XCTAssertNil(paint["fill-opacity"], "See-through, it's drawn twice in some tiles")
        XCTAssertEqual(paint["fill-antialias"] as? Bool, false, "Smoothed, every tile's edge shows as a line")
        XCTAssertNil(paint["fill-outline-color"])
        // Anything it can't mix is left as it was.
        XCTAssertEqual(Land3DGround.solid(["fill-color": "#36b9dc", "fill-opacity": 0.5], over: nil)["fill-opacity"] as? Double, 0.5)
    }

    func testTheGroundsPropertyLinesAreLinesNotAreas() throws {
        let ring = [[-92.14, 36.75], [-92.15, 36.76], [-92.14, 36.76], [-92.14, 36.75]]
        let land: [String: Any] = ["type": "FeatureCollection", "features": [
            ["type": "Feature", "properties": ["neighbor": false], "geometry": ["type": "Polygon", "coordinates": [ring]]],
            ["type": "Feature", "properties": ["neighbor": true], "geometry": ["type": "MultiPolygon", "coordinates": [[ring], [ring, ring]]]],
        ]]
        let style: [String: Any] = ["version": 8, "sources": ["boundary": ["type": "geojson", "data": "asset://Map/native/boundary.geojson"]],
                                    "layers": [["id": "boundary", "type": "line", "source": "boundary"]]]
        let made = try XCTUnwrap(Land3DGround.groundStyle(try JSONSerialization.data(withJSONObject: style), visibility: [:], dark: false, trees: true,
                                                          boundary: try JSONSerialization.data(withJSONObject: land)))
        let sources = try XCTUnwrap((JSONSerialization.jsonObject(with: made) as? [String: Any])?["sources"] as? [String: [String: Any]])
        let features = try XCTUnwrap((sources["boundary"]?["data"] as? [String: Any])?["features"] as? [[String: Any]])
        let shapes = features.compactMap { $0["geometry"] as? [String: Any] }
        XCTAssertEqual(shapes.compactMap { $0["type"] as? String }, ["MultiLineString", "MultiLineString"], "An area is cut at every tile's edge, and the cuts show")
        XCTAssertEqual(shapes.compactMap { ($0["coordinates"] as? [[[Double]]])?.count }, [1, 3])
        XCTAssertEqual((features[1]["properties"] as? [String: Any])?["neighbor"] as? Bool, true, "The layers tell neighbors apart by it")
    }

    func testTheGroundCarriesWhatTheAppDrawsOnTheFlatMap() throws {
        let style: [String: Any] = ["version": 8, "sources": ["trails": ["type": "geojson"], "track": ["type": "geojson", "data": ["type": "FeatureCollection", "features": [Any]()]],
                                                               "pins": ["type": "geojson", "data": ["type": "FeatureCollection", "features": [Any]()]]],
            "layers": [
                ["id": "trail-halo", "type": "line", "source": "trails"], ["id": "trail", "type": "line", "source": "trails"],
                ["id": "track-halo", "type": "line", "source": "track"], ["id": "track", "type": "line", "source": "track"],
                ["id": "pins", "type": "circle", "source": "pins"],
            ]]
        var drawn = Land3DGround.Drawn()
        drawn.track = [[[-92.14, 36.75], [-92.141, 36.751]], [[-92.13, 36.68]]]
        drawn.pins = [[-92.14, 36.75]]
        drawn.route = [[[-92.14, 36.75], [-92.15, 36.76]]]
        drawn.selected = [[-92.14, 36.75], [-92.145, 36.755]]
        drawn.zones = [[[-92.14, 36.75], [-92.15, 36.76], [-92.14, 36.76], [-92.14, 36.75]]]
        drawn.spot = [-92.142, 36.752]
        let made = try XCTUnwrap(Land3DGround.groundStyle(try JSONSerialization.data(withJSONObject: style), visibility: [:], dark: false, trees: true, drawn: drawn))
        let root = try XCTUnwrap(JSONSerialization.jsonObject(with: made) as? [String: Any])
        let layers = try XCTUnwrap(root["layers"] as? [[String: Any]]), sources = try XCTUnwrap(root["sources"] as? [String: [String: Any]])
        XCTAssertEqual(layers.compactMap { $0["id"] as? String },
                       ["app-zones", "trail-halo", "trail", "app-route", "app-selected-trail", "track-halo", "track", "pins", "app-task-spot"],
                       "Zones under the trails, a route and a lit trail over them, a hike's track over those, a task's spot on top")
        let features = { (name: String) in ((sources[name]?["data"] as? [String: Any])?["features"] as? [[String: Any]]) ?? [] }
        XCTAssertEqual(features("track").count, 1, "A track's lone fix isn't a line")
        XCTAssertEqual(features("pins").count, 1)
        XCTAssertEqual(features("app-selected-trail").count, 1)
        XCTAssertEqual((layers[3]["paint"] as? [String: Any])?["line-color"] as? String, Land3DGround.Drawn.lit)
        // With nothing drawn, nothing is added.
        let plain = try XCTUnwrap(Land3DGround.groundStyle(try JSONSerialization.data(withJSONObject: style), visibility: [:], dark: false, trees: true))
        let plainRoot = try XCTUnwrap(JSONSerialization.jsonObject(with: plain) as? [String: Any])
        XCTAssertEqual((plainRoot["layers"] as? [[String: Any]])?.count, 5)
    }

    // MARK: Names

    @MainActor func testWhereTwoCardsWouldOverlapTheMoreImportantNameWinsThenTheNearer() {
        let box = { (x: CGFloat, y: CGFloat) in CGRect(x: x, y: y, width: 80, height: 41) }
        let shown = Land3DCards.shown([
            (id: "parcel", frame: box(100, 100), rank: 5, distance: 100),
            (id: "meadow", frame: box(150, 110), rank: 1, distance: 900),
            (id: "far-structure", frame: box(400, 100), rank: 2, distance: 800),
            (id: "near-structure", frame: box(440, 120), rank: 2, distance: 300),
            (id: "alone", frame: box(700, 300), rank: 5, distance: 50),
            // Just clear of the meadow's card, by the 4 points cards keep apart.
            (id: "beside", frame: box(150 + 80 + 4, 110), rank: 3, distance: 500),
        ])
        XCTAssertEqual(shown, ["meadow", "near-structure", "alone", "beside"])
        XCTAssertEqual(Land3DCards.rank["meadow"], 1)
        XCTAssertEqual(Land3DCards.size(for: "House").height, 24 + 12 + 5, "A capsule, a stem and a dot, as on the hosted map")
    }

    func testATapFindsTheNearestTrail() {
        let line = [SIMD2<Double>(0, 0), SIMD2(100, 0), SIMD2(100, 100)]
        XCTAssertEqual(Land3D.distance(from: SIMD2(50, 7), to: line), 7, accuracy: 1e-9)
        XCTAssertEqual(Land3D.distance(from: SIMD2(104, 50), to: line), 4, accuracy: 1e-9)
        XCTAssertEqual(Land3D.distance(from: SIMD2(-3, -4), to: line), 5, accuracy: 1e-9)
        XCTAssertEqual(Land3D.distance(from: SIMD2(0, 0), to: []), .infinity)
    }

    func testThePackagesOwnStylesMakeGroundStyles() throws {
        let package = try package
        for dark in [false, true] {
            let style = try Data(contentsOf: try XCTUnwrap(package.styleURL(dark: dark)))
            let made = try XCTUnwrap(Land3DGround.groundStyle(style, visibility: OverlayChoices(stored: "").visibility(MapOverlay.list(in: package)), dark: dark, trees: true))
            let root = try XCTUnwrap(JSONSerialization.jsonObject(with: made) as? [String: Any])
            let layers = try XCTUnwrap(root["layers"] as? [[String: Any]]), sources = try XCTUnwrap(root["sources"] as? [String: Any])
            XCTAssertFalse(layers.contains { $0["type"] as? String == "symbol" || ($0["layout"] as? [String: Any])?["visibility"] as? String == "none" })
            XCTAssertFalse(layers.contains { Land3DGround.flatTrees.contains($0["id"] as? String ?? "") })
            XCTAssertEqual(Set(layers.compactMap { $0["source"] as? String }), Set(sources.keys))
            XCTAssertTrue(layers.contains { $0["id"] as? String == "trail-halo" }, "The trails' lanes are on the ground")
            XCTAssertNotNil(Land3DGround.backgroundColor(style))
        }
    }

    func testAZoomShowsAsMuchAsItShould() {
        // MapLibre's world is 512 points at zoom 0, so half of it across 512 points is zoom 1.
        XCTAssertEqual(Land3DGround.zoom(showing: 0.5, across: 512), 1, accuracy: 1e-9)
        let frame = Land3DFrame(originLongitude: -92.14, latitude: 36.75)
        let metersPerPoint = 40_075_016.686 * cos(36.75 * .pi / 180) / (512 * pow(2, 16))
        XCTAssertEqual(Land3DGround.zoom(metersPerPoint: metersPerPoint, frame: frame), 16, accuracy: 1e-6)
    }

    // MARK: The shaders

    func testTheShadersCompileAndTheRendererStarts() throws {
        let device = try XCTUnwrap(MTLCreateSystemDefaultDevice(), "No Metal here")
        let library = try Land3DShaders.library(on: device)
        XCTAssertEqual(Set(library.functionNames), ["skyVertex", "skyFragment", "groundVertex", "groundFragment", "lumpVertex", "trunkVertex", "shadowVertex", "roofVertex", "treesFragment"])
        XCTAssertEqual(MemoryLayout<Land3DUniforms>.stride, 64 + 16 * 16, "A matrix and sixteen vectors, in step with Uniforms in the shaders")
    }

    @MainActor func testTheRendererMakesItsPipelines() throws {
        let device = try XCTUnwrap(MTLCreateSystemDefaultDevice(), "No Metal here")
        XCTAssertNotNil(Land3DRenderer(device: device), "Every pipeline's vertex layout matches its shader")
    }
}
