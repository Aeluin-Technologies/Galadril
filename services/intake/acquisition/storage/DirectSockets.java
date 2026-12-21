package galadril.acquisition;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.Proxy;
import java.net.Socket;

/** Prevent both providers from consulting the ambient SOCKS proxy or proxy selector. */
public final class DirectSockets extends javax.net.SocketFactory implements com.jcraft.jsch.SocketFactory {
    private final int timeout;

    /** pgJDBC instantiates this factory with a fixed, code-owned class name. */
    public DirectSockets() {
        this(5000);
    }

    DirectSockets(int timeout) {
        this.timeout = timeout;
    }

    /** pgJDBC configures and connects its own unconnected socket. */
    @Override public Socket createSocket() {
        return new Socket(Proxy.NO_PROXY);
    }

    /** JSch requires a connected socket. */
    @Override public Socket createSocket(String host, int port) throws IOException {
        Socket socket = createSocket();
        try {
            socket.connect(new InetSocketAddress(host, port), timeout);
            socket.setSoTimeout(timeout);
            return socket;
        } catch (IOException | RuntimeException failure) {
            socket.close();
            throw failure;
        }
    }

    @Override public InputStream getInputStream(Socket socket) throws IOException {
        return socket.getInputStream();
    }

    @Override public OutputStream getOutputStream(Socket socket) throws IOException {
        return socket.getOutputStream();
    }

    @Override public Socket createSocket(InetAddress host, int port) throws IOException {
        throw new Rejected();
    }

    @Override public Socket createSocket(String host, int port, InetAddress local, int localPort)
            throws IOException {
        throw new Rejected();
    }

    @Override public Socket createSocket(InetAddress host, int port, InetAddress local, int localPort)
            throws IOException {
        throw new Rejected();
    }
}
