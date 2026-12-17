package lab.pwm.dialog;

import java.io.Closeable;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.Socket;
import java.net.SocketException;
import java.util.List;
import java.util.zip.CRC32;

/** Hold one admission to the first-party world used in the two-device lesson. */
final class LessonGame implements Closeable {
    private static final int HEADER = 6;
    private static final int MAX_FRAME = 4096;
    private static final int TIMEOUT_MS = 5000;
    private final Socket socket = new Socket(Proxy.NO_PROXY);

    private List<LessonMessages.Role> roles = List.of();

    private LessonGame() {}

    List<LessonMessages.Role> roles() {
        return roles;
    }

    static LessonGame enter(String ticket) throws IOException {
        LessonGame game = new LessonGame();
        try {
            game.connect(ticket);
            return game;
        } catch (IOException | RuntimeException error) {
            game.close();
            throw error;
        }
    }

    private void connect(String ticket) throws IOException {
        socket.connect(new InetSocketAddress("127.0.0.1", 19546), TIMEOUT_MS);
        socket.setSoTimeout(TIMEOUT_MS);
        DataInputStream input = new DataInputStream(socket.getInputStream());
        try {
            LessonMessages.checkWelcome(receive(input, 10001));
            byte[] request = LessonMessages.enter(ticket);
            CRC32 checksum = new CRC32();
            checksum.update(request);
            DataOutputStream output = new DataOutputStream(socket.getOutputStream());
            output.writeInt(HEADER + 8 + request.length);
            output.writeShort(10002);
            output.writeInt(0);
            output.writeInt((int) checksum.getValue());
            output.write(request);
            output.flush();
            roles = LessonMessages.checkAccepted(receive(input, 10003));
        } catch (IllegalArgumentException error) {
            throw new IOException("Unexpected lesson message", error);
        }
        socket.setSoTimeout(0);
    }

    private static byte[] receive(DataInputStream input, int expected) throws IOException {
        int size = input.readInt();
        if (size < HEADER || size > MAX_FRAME || input.readUnsignedShort() != expected) {
            throw new IOException("Unexpected lesson frame");
        }
        byte[] body = new byte[size - HEADER];
        input.readFully(body);
        return body;
    }

    /** The exercise stops before character selection, so the next expected event is EOF. */
    void awaitDisconnect() throws IOException {
        try {
            if (socket.getInputStream().read() != -1) throw new IOException("Unexpected lesson data");
        } catch (SocketException error) {
            if (!socket.isClosed()) throw error;
        }
    }

    @Override public void close() {
        try {
            socket.close();
        } catch (IOException ignored) {}
    }
}
