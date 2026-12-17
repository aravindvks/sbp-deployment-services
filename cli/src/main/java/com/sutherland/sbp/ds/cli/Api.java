package com.sutherland.sbp.ds.cli;

import com.sutherland.sbp.ds.core.Json;
import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;

/** The control plane's API, as the CLI calls it. */
final class Api {

    /** The control plane refused or failed; the message is its problem+json detail. */
    static final class Refused extends RuntimeException {
        private static final long serialVersionUID = 1L;
        final int status;

        Refused(int status, String message) {
            super(message);
            this.status = status;
        }
    }

    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
    private final String base;
    private final String token;

    Api(String base, String token) {
        this.base = base.replaceAll("/+$", "");
        this.token = token;
    }

    Object get(String path) {
        return call("GET", path, null);
    }

    Object post(String path, Map<String, ?> body) {
        return call("POST", path, body == null ? Map.of() : body);
    }

    static String seg(String s) {
        return URLEncoder.encode(s, StandardCharsets.UTF_8).replace("+", "%20");
    }

    private Object call(String method, String path, Object body) {
        HttpRequest.Builder b = HttpRequest.newBuilder(URI.create(base + path))
                .timeout(Duration.ofSeconds(60))
                .header("Accept", "application/json")
                .method(method, body == null ? HttpRequest.BodyPublishers.noBody() : HttpRequest.BodyPublishers.ofString(Json.write(body)));
        if (token != null && !token.isBlank()) {
            b.header("Authorization", "Bearer " + token);
        }
        if (body != null) {
            b.header("Content-Type", "application/json");
        }
        HttpResponse<String> r;
        try {
            r = http.send(b.build(), HttpResponse.BodyHandlers.ofString());
        } catch (IOException e) {
            throw new Refused(0, "cannot reach the control plane at " + base + ": " + e.getMessage());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new Refused(0, "interrupted");
        }
        if (r.statusCode() == 401) {
            throw new Refused(401, "not signed in, or the sign-in has expired: run 'sbp-ds login'");
        }
        if (r.statusCode() / 100 != 2) {
            String detail = r.body();
            try {
                Object d = Json.object(r.body()).get("detail");
                if (d != null) {
                    detail = String.valueOf(d);
                }
            } catch (RuntimeException ignored) {
                // not problem+json: show the body
            }
            throw new Refused(r.statusCode(), detail == null || detail.isBlank() ? "HTTP " + r.statusCode() : detail);
        }
        return r.body() == null || r.body().isBlank() ? null : Json.parse(r.body());
    }
}
