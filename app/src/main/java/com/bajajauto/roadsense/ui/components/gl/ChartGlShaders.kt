package com.bajajauto.roadsense.ui.components.gl

/**
 * GLSL ES 3.00 (`#version 300 es`) shaders for the off-UI-thread OpenGL Signal Chart renderer.
 * Reuses [BevGlShaders.compileProgram] and [BevGlShaders.TEXT_FRAGMENT_SHADER].
 */
object ChartGlShaders {

    const val SOLID_VERTEX_SHADER = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
layout(location = 1) in vec4 aColor;
uniform vec2 uViewport;
out vec4 vColor;
void main() {
    vec2 ndc = vec2(
        (aPos.x / uViewport.x) * 2.0 - 1.0,
        1.0 - (aPos.y / uViewport.y) * 2.0
    );
    gl_Position = vec4(ndc, 0.0, 1.0);
    vColor = aColor;
}
"""

    const val SOLID_FRAGMENT_SHADER = """#version 300 es
precision highp float;
in vec4 vColor;
out vec4 fragColor;
void main() {
    if (vColor.a <= 0.005) discard;
    fragColor = vColor;
}
"""

    const val TRACE_VERTEX_SHADER = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
layout(location = 1) in vec4 aColor;
layout(location = 2) in float aEdge;
uniform vec2 uViewport;
out vec4 vColor;
out float vEdge;
void main() {
    vec2 ndc = vec2(
        (aPos.x / uViewport.x) * 2.0 - 1.0,
        1.0 - (aPos.y / uViewport.y) * 2.0
    );
    gl_Position = vec4(ndc, 0.0, 1.0);
    vColor = aColor;
    vEdge = aEdge;
}
"""

    const val TRACE_FRAGMENT_SHADER = """#version 300 es
precision highp float;
in vec4 vColor;
in float vEdge;
out vec4 fragColor;
void main() {
    float alpha = vColor.a * (1.0 - smoothstep(0.60, 1.0, abs(vEdge)));
    if (alpha <= 0.01) discard;
    fragColor = vec4(vColor.rgb, alpha);
}
"""

    const val TEXT_2D_VERTEX_SHADER = """#version 300 es
precision highp float;
layout(location = 0) in vec2 aPos;
layout(location = 1) in vec2 aUv;
layout(location = 2) in vec4 aColor;
uniform vec2 uViewport;
out vec2 vUv;
out vec4 vColor;
void main() {
    vec2 ndc = vec2(
        (aPos.x / uViewport.x) * 2.0 - 1.0,
        1.0 - (aPos.y / uViewport.y) * 2.0
    );
    gl_Position = vec4(ndc, 0.0, 1.0);
    vUv = aUv;
    vColor = aColor;
}
"""
}
