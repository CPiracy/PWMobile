import java.lang.reflect.Array;
import java.lang.reflect.Method;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.util.Arrays;

public final class GpuAstcArrayControl {
    private static final int[] EXPECTED = {255, 0, 0, 255, 0, 255, 0, 255};

    private static Object invoke(Class<?> owner, String name, Object... args) throws Exception {
        for (Method method : owner.getMethods()) {
            Class<?>[] types = method.getParameterTypes();
            if (!method.getName().equals(name) || types.length != args.length) {
                continue;
            }
            boolean matches = true;
            for (int i = 0; i < args.length; i++) {
                if (!types[i].isInstance(args[i]) && !(types[i] == int.class && args[i] instanceof Integer)
                        && !(types[i] == float.class && args[i] instanceof Float)
                        && !(types[i] == boolean.class && args[i] instanceof Boolean)) {
                    matches = false;
                    break;
                }
            }
            if (matches) {
                return method.invoke(null, args);
            }
        }
        throw new NoSuchMethodException(name);
    }

    private static int compile(Class<?> gl, int type, String source) throws Exception {
        int shader = (Integer) invoke(gl, "glCreateShader", type);
        invoke(gl, "glShaderSource", shader, source);
        invoke(gl, "glCompileShader", shader);
        int[] compiled = new int[1];
        invoke(gl, "glGetShaderiv", shader, 0x8B81, compiled, 0);
        if (compiled[0] == 0) {
            throw new IllegalStateException((String) invoke(gl, "glGetShaderInfoLog", shader));
        }
        return shader;
    }

    private static void require(Object ok) {
        if (!Boolean.TRUE.equals(ok)) {
            throw new IllegalStateException("EGL operation failed");
        }
    }

    private static boolean sample(Class<?> gl, int texture, boolean compressed) throws Exception {
        final int target = 0x8C1A;
        invoke(gl, "glBindTexture", target, texture);
        invoke(gl, "glTexParameteri", target, 0x2801, 0x2600);
        invoke(gl, "glTexParameteri", target, 0x2800, 0x2600);
        if (compressed) {
            byte[] header = {(byte) 0xfc, (byte) 0xfd, -1, -1, -1, -1, -1, -1};
            byte[] red = {-1, -1, 0, 0, 0, 0, -1, -1};
            byte[] green = {0, 0, -1, -1, 0, 0, -1, -1};
            ByteBuffer data = ByteBuffer.allocateDirect(32);
            data.put(header).put(red).put(header).put(green).position(0);
            invoke(gl, "glCompressedTexImage3D", target, 0, 0x93d7, 8, 8, 2, 0, 32, data);
        } else {
            ByteBuffer data = ByteBuffer.allocateDirect(8);
            data.put(new byte[] {-1, 0, 0, -1, 0, -1, 0, -1}).position(0);
            invoke(gl, "glTexImage3D", target, 0, 0x8058, 1, 1, 2, 0, 0x1908, 0x1401, data);
        }
        int uploadError = (Integer) invoke(gl, "glGetError");
        invoke(gl, "glClearColor", 0.0f, 0.0f, 1.0f, 1.0f);
        invoke(gl, "glClear", 0x4000);
        invoke(gl, "glDrawArrays", 4, 0, 3);
        ByteBuffer pixels = ByteBuffer.allocateDirect(8);
        invoke(gl, "glReadPixels", 0, 0, 2, 1, 0x1908, 0x1401, pixels);
        int drawError = (Integer) invoke(gl, "glGetError");
        int[] result = new int[8];
        for (int i = 0; i < result.length; i++) {
            result[i] = Byte.toUnsignedInt(pixels.get(i));
        }
        System.out.printf("%s upload=0x%x draw=0x%x rgba=%s%n",
                compressed ? "ASTC_8X8_SRGB_ARRAY" : "RGBA8_ARRAY", uploadError, drawError, Arrays.toString(result));
        return uploadError == 0 && drawError == 0 && Arrays.equals(result, EXPECTED);
    }

    public static void main(String[] args) throws Exception {
        Class<?> egl = Class.forName("android.opengl.EGL14");
        Class<?> gl = Class.forName("android.opengl.GLES30");
        Object display = invoke(egl, "eglGetDisplay", 0);
        int[] version = new int[2];
        require(invoke(egl, "eglInitialize", display, version, 0, version, 1));
        int[] config = {0x3033, 1, 0x3040, 0x40, 0x3024, 8, 0x3023, 8, 0x3022, 8, 0x3021, 8, 0x3038};
        Object configs = Array.newInstance(Class.forName("android.opengl.EGLConfig"), 1);
        require(invoke(egl, "eglChooseConfig", display, config, 0, configs, 0, 1, new int[1], 0));
        Object chosen = Array.get(configs, 0);
        Object context = invoke(egl, "eglCreateContext", display, chosen, egl.getField("EGL_NO_CONTEXT").get(null),
                new int[] {0x3098, 3, 0x3038}, 0);
        Object surface = invoke(egl, "eglCreatePbufferSurface", display, chosen,
                new int[] {0x3057, 2, 0x3056, 1, 0x3038}, 0);
        require(invoke(egl, "eglMakeCurrent", display, surface, surface, context));
        System.out.println("GL_RENDERER=" + invoke(gl, "glGetString", 0x1F01));
        String extensions = (String) invoke(gl, "glGetString", 0x1F03);
        System.out.println("GL_KHR_texture_compression_astc_ldr="
                + Arrays.asList(extensions.split(" ")).contains("GL_KHR_texture_compression_astc_ldr"));

        int program = (Integer) invoke(gl, "glCreateProgram");
        invoke(gl, "glAttachShader", program, compile(gl, 0x8B31, "#version 300 es\n"
                + "layout(location=0) in vec2 point; void main(){ gl_Position=vec4(point,0,1); }"));
        invoke(gl, "glAttachShader", program, compile(gl, 0x8B30, "#version 300 es\n"
                + "precision highp float; uniform highp sampler2DArray picture; out vec4 rgba; "
                + "void main(){ rgba=texture(picture,vec3(0.5,0.5,floor(gl_FragCoord.x))); }"));
        invoke(gl, "glLinkProgram", program);
        int[] linked = new int[1];
        invoke(gl, "glGetProgramiv", program, 0x8B82, linked, 0);
        if (linked[0] == 0) {
            throw new IllegalStateException((String) invoke(gl, "glGetProgramInfoLog", program));
        }
        invoke(gl, "glUseProgram", program);
        int[] vertexArray = new int[1];
        int[] vertexBuffer = new int[1];
        ByteBuffer data = ByteBuffer.allocateDirect(24).order(ByteOrder.nativeOrder());
        data.asFloatBuffer().put(new float[] {-1, -1, 3, -1, -1, 3});
        invoke(gl, "glGenVertexArrays", 1, vertexArray, 0);
        invoke(gl, "glBindVertexArray", vertexArray[0]);
        invoke(gl, "glGenBuffers", 1, vertexBuffer, 0);
        invoke(gl, "glBindBuffer", 0x8892, vertexBuffer[0]);
        invoke(gl, "glBufferData", 0x8892, 24, data, 0x88E4);
        invoke(gl, "glVertexAttribPointer", 0, 2, 0x1406, false, 0, 0);
        invoke(gl, "glEnableVertexAttribArray", 0);
        int[] frame = new int[1];
        int[] color = new int[1];
        invoke(gl, "glGenFramebuffers", 1, frame, 0);
        invoke(gl, "glGenRenderbuffers", 1, color, 0);
        invoke(gl, "glBindFramebuffer", 0x8D40, frame[0]);
        invoke(gl, "glBindRenderbuffer", 0x8D41, color[0]);
        invoke(gl, "glRenderbufferStorage", 0x8D41, 0x8058, 2, 1);
        invoke(gl, "glFramebufferRenderbuffer", 0x8D40, 0x8CE0, 0x8D41, color[0]);
        if ((Integer) invoke(gl, "glCheckFramebufferStatus", 0x8D40) != 0x8CD5) {
            throw new IllegalStateException("Missing framebuffer");
        }
        int[] textures = new int[2];
        invoke(gl, "glGenTextures", 2, textures, 0);
        invoke(gl, "glViewport", 0, 0, 2, 1);
        boolean rgbaWorks = sample(gl, textures[0], false);
        boolean astcWorks = sample(gl, textures[1], true);
        Object noSurface = egl.getField("EGL_NO_SURFACE").get(null);
        require(invoke(egl, "eglMakeCurrent", display, noSurface, noSurface, egl.getField("EGL_NO_CONTEXT").get(null)));
        require(invoke(egl, "eglDestroySurface", display, surface));
        require(invoke(egl, "eglDestroyContext", display, context));
        require(invoke(egl, "eglTerminate", display));
        require(invoke(egl, "eglReleaseThread"));
        if (!rgbaWorks) {
            System.exit(2);
        }
        if (!astcWorks) {
            System.exit(1);
        }
    }
}
