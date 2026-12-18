package com.sutherland.sbp.ds.cli;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import com.sutherland.sbp.ds.core.Json;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

/** The CLI against a fake control plane and a fake identity provider (the JDK's HTTP server). */
class CliTest {

    HttpServer server;
    String base;
    Path home;
    final List<String> calls = new ArrayList<>();
    final Map<String, String> bodies = new HashMap<>();
    final AtomicInteger polls = new AtomicInteger();

    @BeforeEach
    void start() throws IOException {
        home = Files.createTempDirectory("sbp-ds-cli");
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/", this::handle);
        server.start();
        base = "http://127.0.0.1:" + server.getAddress().getPort();
    }

    @AfterEach
    void stop() {
        server.stop(0);
    }

    void handle(HttpExchange x) throws IOException {
        String path = x.getRequestURI().getPath();
        String query = x.getRequestURI().getRawQuery();
        String body = new String(x.getRequestBody().readAllBytes(), StandardCharsets.UTF_8);
        String auth = x.getRequestHeaders().getFirst("Authorization");
        calls.add(x.getRequestMethod() + " " + path + (query == null ? "" : "?" + query));
        bodies.put(path, body);
        int status = 200;
        String answer;
        if (path.equals("/idp/.well-known/openid-configuration")) {
            answer = Json.write(Map.of("device_authorization_endpoint", base + "/idp/device", "token_endpoint", base + "/idp/token"));
        } else if (path.equals("/idp/device")) {
            answer = Json.write(Map.of("device_code", "dc1", "user_code", "WDJB-MJHT", "verification_uri", base + "/idp/activate",
                    "interval", 1, "expires_in", 30));
        } else if (path.equals("/idp/token")) {
            answer = polls.incrementAndGet() < 2 ? Json.write(Map.of("error", "authorization_pending"))
                    : Json.write(Map.of("access_token", "tok-123", "token_type", "Bearer"));
        } else if (!"Bearer tok-123".equals(auth)) {
            status = 401;
            answer = "";
        } else if (path.equals("/api/me")) {
            answer = Json.write(Map.of("name", "asha", "roles", List.of("sbp-ds-releaser")));
        } else if (path.equals("/api/banks/sample-bank-uk/environments")) {
            answer = Json.write(List.of(
                    Map.of("name", "dev", "cloud", "oci", "planned", false, "release", "2026.12.1",
                            "commit", "79c4b190843406c33967725dffeb378a0dbf1e4d", "approvers", List.of(), "changeWindows", List.of()),
                    Map.of("name", "prod", "cloud", "oci", "planned", true, "approvers", List.of("a", "b"),
                            "changeWindows", List.of("Tue 22:00-02:00 (next day) Europe/London"))));
        } else if (path.equals("/api/banks/sample-bank-uk/clusters")) {
            answer = Json.write(List.of(Map.of("name", "nonprod", "cloud", "oci", "environments", List.of("dev", "demo"),
                    "infrastructure", true, "approvedPlan", Map.of("counts", Map.of("add", 3, "change", 0, "destroy", 0, "replace", 0)))));
        } else if (path.endsWith("/infra-plans")) {
            status = 202;
            answer = Json.write(Map.of("id", "0b3e5c1a-6f0e-4a8c-9d2b-1f2e3d4c5b6a", "kind", "infra-plan", "cluster", "nonprod"));
        } else if (path.endsWith("/releases")) {
            status = 202;
            answer = Json.write(Map.of("id", "0b3e5c1a-6f0e-4a8c-9d2b-1f2e3d4c5b6a", "kind", "release", "environment", "dev",
                    "release", "2026.12.2", "commit", "abcdef123456"));
        } else if (path.endsWith("/approve")) {
            status = 403;
            answer = Json.write(Map.of("title", "Forbidden",
                    "detail", "the requester cannot approve their own release to demo (four eyes)"));
        } else {
            status = 404;
            answer = Json.write(Map.of("detail", "no such thing"));
        }
        byte[] b = answer.getBytes(StandardCharsets.UTF_8);
        x.sendResponseHeaders(status, b.length == 0 ? -1 : b.length);
        if (b.length > 0) {
            x.getResponseBody().write(b);
        }
        x.close();
    }

    record Run(int code, String out, String err) {
    }

    Run run(String... args) {
        ByteArrayOutputStream o = new ByteArrayOutputStream();
        ByteArrayOutputStream e = new ByteArrayOutputStream();
        Map<String, String> env = Map.of("SBP_DS_HOME", home.toString());
        int code = new Main(new PrintStream(o, true, StandardCharsets.UTF_8), new PrintStream(e, true, StandardCharsets.UTF_8),
                env, s -> { }).run(args);
        return new Run(code, o.toString(StandardCharsets.UTF_8), e.toString(StandardCharsets.UTF_8));
    }

    @Test
    void loginThenStatus() throws IOException {
        Run login = run("login", "--url", base, "--issuer", base + "/idp", "--client-id", "sbp-ds-cli");
        assertEquals(0, login.code(), login.err());
        assertTrue(login.out().contains("enter the code WDJB-MJHT"), login.out());
        assertTrue(login.out().contains("Signed in to " + base + " as asha"), login.out());
        assertEquals("tok-123", Files.readString(home.resolve("token")));
        assertTrue(!Files.readString(home.resolve("config")).contains("tok-123"), "the settings file holds no token");

        Run status = run("status", "sample-bank-uk");
        assertEquals(0, status.code(), status.err());
        assertTrue(status.out().contains("dev"), status.out());
        assertTrue(status.out().contains("79c4b1908434"), "short commit: " + status.out());
        assertTrue(status.out().contains("planned"), status.out());
        assertTrue(status.out().contains("windows Tue 22:00-02:00"), status.out());
    }

    @Test
    void releaseSendsTheRequest() throws IOException {
        Files.writeString(home.resolve("token"), "tok-123");
        Run r = run("release", "sample-bank-uk", "dev", "--release", "2026.12.2", "--commit", "abcdef123456", "--url", base);
        assertEquals(0, r.code(), r.err());
        assertTrue(calls.contains("POST /api/banks/sample-bank-uk/environments/dev/releases"), calls.toString());
        Map<String, Object> sent = Json.object(bodies.get("/api/banks/sample-bank-uk/environments/dev/releases"));
        assertEquals("2026.12.2", sent.get("release"));
        assertEquals("abcdef123456", sent.get("commit"));
        assertTrue(r.out().contains("Requested release to dev"), r.out());
    }

    @Test
    void checksBeforeCalling() {
        Run r = run("release", "sample-bank-uk", "dev", "--release", "2026.12.02", "--commit", "abcdef1", "--url", base);
        assertEquals(2, r.code());
        assertTrue(r.err().contains("no leading zeros"), r.err());
        assertTrue(calls.isEmpty(), "nothing sent");
        assertEquals(2, run("release", "sample-bank-uk", "dev", "--url", base).code(), "--release is required");
        assertEquals(2, run("approve", "sample-bank-uk", "abc", "--url", base).code(), "pr must be a number");
        assertEquals(2, run("frobnicate", "--url", base).code());
    }

    @Test
    void refusalsShowTheControlPlanesReason() throws IOException {
        Files.writeString(home.resolve("token"), "tok-123");
        Run r = run("approve", "sample-bank-uk", "#12", "--url", base);
        assertEquals(1, r.code());
        assertTrue(r.err().contains("four eyes"), r.err());
        assertTrue(calls.contains("POST /api/banks/sample-bank-uk/pulls/12/approve"), calls.toString());
    }

    @Test
    void notSignedIn() {
        Run r = run("banks", "--url", base);
        assertEquals(1, r.code());
        assertTrue(r.err().contains("sbp-ds login"), r.err());
    }

    @Test
    void clustersAndInfraPlans() throws IOException {
        Files.writeString(home.resolve("token"), "tok-123");
        Run c = run("clusters", "sample-bank-uk", "--url", base);
        assertEquals(0, c.code(), c.err());
        assertTrue(c.out().contains("nonprod") && c.out().contains("infra/nonprod/") && c.out().contains("add=3"), c.out());
        Run p = run("plan-infra", "sample-bank-uk", "nonprod", "--url", base);
        assertEquals(0, p.code(), p.err());
        assertTrue(calls.contains("POST /api/banks/sample-bank-uk/clusters/nonprod/infra-plans"), calls.toString());
        assertTrue(p.out().contains("infrastructure plan for cluster nonprod"), p.out());
    }

    @Test
    void jsonOutput() throws IOException {
        Files.writeString(home.resolve("token"), "tok-123");
        Run r = run("whoami", "--json", "--url", base);
        assertEquals(0, r.code(), r.err());
        assertEquals("asha", Json.object(r.out().trim()).get("name"));
    }
}
