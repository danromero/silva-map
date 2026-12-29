import Metal

/// The 3D view's shaders, as Metal source the app compiles when 3D first turns on. Kept as source rather than a `.metal` file
/// so a build needs no Metal toolchain, which Xcode downloads apart from itself and a build machine may not have; `Land3DDataTests` compiles it, so a mistake here fails a check and not a launch.
enum Land3DShaders {
    static func library(on device: MTLDevice) throws -> MTLLibrary {
        let options = MTLCompileOptions()
        // The shaders' arithmetic is the web's, written out; nothing here wants the compiler reordering it.
        options.mathMode = .safe
        return try device.makeLibrary(source: source, options: options)
    }

    static let source = #"""
#include <metal_stdlib>
using namespace metal;

// The 3D view's shaders: the hosted map's VERTEX and FRAGMENT in cloud/src/client/trees3d.ts, ported line for line, with its
// TRUNK, SHADOW and ROOF variants as vertex functions of their own; then the ground and the sky, which MapLibre draws on the web.
// Everything is in the local frame: meters east, north and up. The target isn't sRGB, so gamma is worked by hand, as on the web.

// Kept in step with Land3DUniforms in Land3DRenderer.swift.
struct Uniforms {
    float4x4 matrix;
    float4 sun;
    // xyz, and w: whether the ground has its far photograph.
    float4 camera;
    float4 fog;
    // From and to, in meters, and how strong.
    float4 fogRange;
    // Each photograph's place: u = dot(xy, east and north) + z; its w says whether that photograph is there. Far is the whole
    // land, mid the ground in view, near the foreground at the camera's own scale.
    float4 farU;
    float4 farV;
    float4 midU;
    float4 midV;
    float4 nearU;
    float4 nearV;
    float4 paper;
    float4 sky;
    float4 horizon;
    // The view's right, up and forward for a screen's corner, for the sky. skyRight.w: the sidebar's shift.
    float4 skyRight;
    float4 skyUp;
    float4 skyForward;
};

struct Varyings {
    float4 position [[position]];
    float3 normal;
    float3 world;
    float3 color;
    float ao;
    float kind [[flat]];
};

struct LumpIn {
    float3 position [[attribute(0)]];
    float3 center [[attribute(1)]];
    uint4 shape [[attribute(2)]];
    uint4 color [[attribute(3)]];
    uint4 extra [[attribute(4)]];
    int3 crown [[attribute(5)]];
};

struct TrunkIn {
    float3 position [[attribute(0)]];
    float3 center [[attribute(1)]];
    uint4 shape [[attribute(2)]];
    int2 slope [[attribute(3)]];
};

struct RoofIn {
    float3 position [[attribute(0)]];
    float3 normal [[attribute(1)]];
    float3 color [[attribute(2)]];
};

// A lump: a sphere roughened so no two are alike. A conifer's tier is a skirt, flat below and narrowing up; its tip a spire.
vertex Varyings lumpVertex(LumpIn in [[stage_in]], constant Uniforms &u [[buffer(2)]], constant float &inflate [[buffer(3)]]) {
    Varyings out;
    float3 radii = float3(in.shape.xyz) * 0.05 * inflate, d = in.position, s = d;
    float kind = float(in.color.w), seed = float(in.extra.y) * 0.0246;
    if (kind > 1.5) { s.xy *= 1.0 - 0.8 * max(d.z, 0.0); s.z = d.z > 0.0 ? d.z * 1.25 : d.z * 0.35; }
    else if (kind > 0.5) { s.xy *= 1.0 - 0.6 * max(d.z, 0.0); s.z = d.z > 0.0 ? d.z : d.z * 0.28; }
    // Two crossed waves over the sphere, turned by the lump's seed: as lumpy as noise, for a fraction of the work.
    s *= 1.0 + sin(dot(d, float3(4.1, 2.7, 3.3)) + seed) * sin(dot(d, float3(-2.3, 3.9, 1.7)) + seed * 1.7) * (kind > 0.5 ? 0.1 : 0.19);
    float turn = float(in.shape.w) * 0.02454369, c = cos(turn), sn = sin(turn);
    float3 local = s * radii;
    local.xy = float2(c * local.x - sn * local.y, sn * local.x + c * local.y);
    float3 n = d / max(radii, float3(0.2));
    if (kind > 0.5) n.z = d.z > 0.0 ? n.z * 0.7 + length(n.xy) * 0.5 : n.z * 2.0;
    n = normalize(float3(c * n.x - sn * n.y, sn * n.x + c * n.y, n.z));
    // Shaded as one crown: each lump's normal bent toward the way out from the crown's middle, so neighbors don't show dark
    // slivers between them. Conifers less, to keep their tiers.
    float3 outward = normalize(float3(in.crown) * 0.25 + local + float3(0.0, 0.0, 0.001));
    out.normal = normalize(mix(n, outward, kind > 0.5 ? 0.3 : 0.6));
    float3 world = in.center + local;
    // Colors arrive graded (Land3D.grade); light is worked in linear terms.
    out.color = pow(float3(in.color.rgb) / 255.0, float3(2.2));
    // Hollows: a crown's underside, and a little each lump's.
    out.ao = mix(0.62, 1.0, smoothstep(-0.85, 0.65, outward.z)) * mix(0.85, 1.0, smoothstep(-1.0, 0.75, d.z));
    out.kind = kind;
    out.world = world;
    out.position = u.matrix * float4(world, 1.0);
    return out;
}

// A trunk: radius in centimeters, height in quarter meters, from half a meter under the ground; darker toward its foot.
vertex Varyings trunkVertex(TrunkIn in [[stage_in]], constant Uniforms &u [[buffer(2)]]) {
    Varyings out;
    float r = float(in.shape.x) * 0.01, height = float(in.shape.y) * 0.25;
    float3 world = in.center + float3(in.position.xy * r * mix(1.0, 0.55, in.position.z), in.position.z * height - 0.5);
    out.normal = float3(in.position.xy, 0.2);
    out.color = float3(0.089, 0.063, 0.043);
    out.ao = mix(0.5, 0.9, in.position.z);
    out.kind = 3.0;
    out.world = world;
    out.position = u.matrix * float4(world, 1.0);
    return out;
}

// A soft shadow on the ground under a crown, a little away from the sun, lying on the ground's slope there.
vertex Varyings shadowVertex(TrunkIn in [[stage_in]], constant Uniforms &u [[buffer(2)]]) {
    Varyings out;
    float reach = max(float(in.shape.z) * 0.1, 1.0);
    float2 away = -normalize(u.sun.xy) * reach * 0.3, at = away + in.position.xy * reach * 1.3;
    float3 world = in.center + float3(at, dot(at, float2(in.slope) * 0.005) + 0.35);
    out.normal = float3(in.position.xy, 0.0);
    out.color = float3(1.0);
    out.ao = 1.0;
    out.kind = 5.0;
    out.world = world;
    out.position = u.matrix * float4(world, 1.0);
    return out;
}

// A building's walls and roof, in the colors its file gives.
vertex Varyings roofVertex(RoofIn in [[stage_in]], constant Uniforms &u [[buffer(2)]]) {
    Varyings out;
    out.normal = in.normal;
    out.color = pow(in.color, float3(2.2));
    out.ao = 1.0;
    out.kind = 4.0;
    out.world = in.position;
    out.position = u.matrix * float4(in.position, 1.0);
    return out;
}

static float hash3(float3 p) { p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
static float vnoise(float3 x) {
    float3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
    return mix(mix(mix(hash3(i), hash3(i + float3(1, 0, 0)), f.x), mix(hash3(i + float3(0, 1, 0)), hash3(i + float3(1, 1, 0)), f.x), f.y),
               mix(mix(hash3(i + float3(0, 0, 1)), hash3(i + float3(1, 0, 1)), f.x), mix(hash3(i + float3(0, 1, 1)), hash3(i + float3(1, 1, 1)), f.x), f.y), f.z);
}

fragment float4 treesFragment(Varyings in [[stage_in]], constant Uniforms &u [[buffer(2)]]) {
    // A shadow, multiplied into the ground by the blend.
    if (in.kind > 4.5) { return float4(float3(1.0 - 0.32 * (1.0 - smoothstep(0.15, 1.0, length(in.normal.xy)))), 1.0); }
    float3 n = normalize(in.normal), base = in.color;
    float3 dx = dfdx(in.world), dy = dfdy(in.world);
    // A building: flat facets, facing the way its vertices say is out.
    if (in.kind > 3.5) { float3 f = normalize(cross(dx, dy)); n = dot(f, in.normal) < 0.0 ? -f : f; }
    float leaf = 1.0;
    // Foliage close enough for its leaves to show: the surface bumped by noise a meter and a third of a meter across, darker in
    // its hollows. Farther, where a pixel covers more than a few centimeters, the bumps would only shimmer, so they fade out.
    float near = 1.0 - smoothstep(0.06, 0.15, max(length(dx), length(dy)));
    if (in.kind < 2.5 && near > 0.0) {
        float h = vnoise(in.world * 1.25) * 0.62 + vnoise(in.world * 3.3) * 0.38;
        float3 r1 = cross(dy, n), r2 = cross(n, dx);
        float det = dot(dx, r1);
        n = normalize(abs(det) * n - near * 0.35 * sign(det) * (dfdx(h) * r1 + dfdy(h) * r2));
        leaf = mix(1.0, mix(0.7, 1.12, h), near);
    }
    float sun = clamp((dot(n, u.sun.xyz) + 0.35) / 1.35, 0.0, 1.0);
    float3 sky = mix(float3(0.36, 0.34, 0.28), float3(0.78, 0.86, 1.0), n.z * 0.5 + 0.5);
    float3 color = base * (sky * 0.7 + float3(1.0, 0.94, 0.82) * sun * 0.85) * in.ao * leaf;
    // Light through the leaves at a crown's rim.
    if (in.kind < 2.5) color += base * pow(1.0 - max(dot(n, normalize(u.camera.xyz - in.world)), 0.0), 3.0) * 0.3;
    color = pow(color, float3(1.0 / 2.2));
    float haze = smoothstep(u.fogRange.x, u.fogRange.y, distance(u.camera.xyz, in.world));
    return float4(mix(color, u.fog.rgb, haze * u.fogRange.z), 1.0);
}

// MARK: The ground

struct GroundVaryings {
    float4 position [[position]];
    float3 world;
};

vertex GroundVaryings groundVertex(const device packed_float3 *vertices [[buffer(0)]], uint id [[vertex_id]], constant Uniforms &u [[buffer(2)]]) {
    GroundVaryings out;
    out.world = float3(vertices[id]);
    out.position = u.matrix * float4(out.world, 1.0);
    return out;
}

// How far inside a photograph a place is, 0 at its edge to 1 a little way in, so one fades into what's under it.
static float inside(float2 uv, float margin) {
    float2 edge = min(uv, 1.0 - uv);
    return clamp(min(edge.x, edge.y) / margin, 0.0, 1.0);
}

fragment float4 groundFragment(GroundVaryings in [[stage_in]], constant Uniforms &u [[buffer(2)]],
                               texture2d<float> farMap [[texture(0)]], texture2d<float> midMap [[texture(1)]], texture2d<float> nearMap [[texture(2)]],
                               sampler mapSampler [[sampler(0)]]) {
    float3 color = u.paper.rgb;
    if (u.camera.w > 0.5) {
        float2 uv = float2(dot(u.farU.xy, in.world.xy) + u.farU.z, dot(u.farV.xy, in.world.xy) + u.farV.z);
        color = mix(color, farMap.sample(mapSampler, uv).rgb, inside(uv, 0.004));
    } else {
        // Before the first photograph arrives: the map's paper, shaded by the ground's own shape.
        float3 n = normalize(cross(dfdx(in.world), dfdy(in.world)));
        n = n.z < 0.0 ? -n : n;
        color *= 0.82 + 0.18 * clamp(dot(n, u.sun.xyz) * 1.6, 0.0, 1.0);
    }
    // The sharper photographs over the whole land's, each fading into the one under it at its edge.
    if (u.midU.w > 0.5) {
        float2 uv = float2(dot(u.midU.xy, in.world.xy) + u.midU.z, dot(u.midV.xy, in.world.xy) + u.midV.z);
        float within = inside(uv, 0.06);
        if (within > 0.0) color = mix(color, midMap.sample(mapSampler, uv).rgb, within);
    }
    if (u.nearU.w > 0.5) {
        float2 uv = float2(dot(u.nearU.xy, in.world.xy) + u.nearU.z, dot(u.nearV.xy, in.world.xy) + u.nearV.z);
        float within = inside(uv, 0.08);
        if (within > 0.0) color = mix(color, nearMap.sample(mapSampler, uv).rgb, within);
    }
    float haze = smoothstep(u.fogRange.x, u.fogRange.y, distance(u.camera.xyz, in.world));
    return float4(mix(color, u.fog.rgb, haze * u.fogRange.z), 1.0);
}

// MARK: The sky

struct SkyVaryings {
    float4 position [[position]];
    float3 direction;
};

// One triangle over the whole screen, at the far plane.
vertex SkyVaryings skyVertex(uint id [[vertex_id]], constant Uniforms &u [[buffer(2)]]) {
    SkyVaryings out;
    float2 at = float2(id == 1 ? 3.0 : -1.0, id == 2 ? 3.0 : -1.0);
    out.position = float4(at, 0.0, 1.0);
    out.direction = u.skyForward.xyz + u.skyRight.xyz * (at.x - u.skyRight.w) + u.skyUp.xyz * at.y;
    return out;
}

// The map's paper sky: its horizon color where the land ends, rising to the sky's color.
fragment float4 skyFragment(SkyVaryings in [[stage_in]], constant Uniforms &u [[buffer(2)]]) {
    float rise = normalize(in.direction).z;
    return float4(mix(u.horizon.rgb, u.sky.rgb, smoothstep(0.0, 0.32, rise)), 1.0);
}
"""#
}
