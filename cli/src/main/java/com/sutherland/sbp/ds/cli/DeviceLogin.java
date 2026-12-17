package com.sutherland.sbp.ds.cli;

import com.sutherland.sbp.ds.core.Json;
import java.io.IOException;
import java.io.PrintStream;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.stream.Collectors;

/**
 * Sign-in with the OAuth device flow (RFC 8628), which Keycloak and Entra ID both offer: the CLI shows a code, the
 * person signs in in a browser, the CLI receives a token. No password passes through the CLI.
 */
final class DeviceLogin {

    interface Sleeper {
        void sleep(long seconds) throws InterruptedException;
    }

    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(10)).build();
    private final Sleeper sleeper;

    DeviceLogin(Sleeper sleeper) {
        this.sleeper = sleeper;
    }

    /** Returns the access token. */
    String login(String issuer, String clientId, String scope, PrintStream out) {
        Map<String, Object> discovery = getJson(issuer.replaceAll("/+$", "") + "/.well-known/openid-configuration");
        Object deviceEndpoint = discovery.get("device_authorization_endpoint");
        Object tokenEndpoint = discovery.get("token_endpoint");
        if (deviceEndpoint == null || tokenEndpoint == null) {
            throw new Api.Refused(0, issuer + " does not offer the device flow (no device_authorization_endpoint)");
        }
        Map<String, String> start = new LinkedHashMap<>();
        start.put("client_id", clientId);
        start.put("scope", scope);
        Map<String, Object> device = postForm(String.valueOf(deviceEndpoint), start);
        if (device.get("device_code") == null) {
            throw new Api.Refused(0, "sign-in refused: " + device.getOrDefault("error_description", device.get("error")));
        }
        Object complete = device.get("verification_uri_complete");
        out.println("To sign in, open " + (complete != null ? complete : device.get("verification_uri"))
                + (complete != null ? "" : " and enter the code " + device.get("user_code")));
        long interval = number(device.get("interval"), 5);
        long expires = number(device.get("expires_in"), 600);
        Map<String, String> poll = new LinkedHashMap<>();
        poll.put("grant_type", "urn:ietf:params:oauth:grant-type:device_code");
        poll.put("device_code", String.valueOf(device.get("device_code")));
        poll.put("client_id", clientId);
        for (long waited = 0; waited < expires; waited += interval) {
            try {
                sleeper.sleep(interval);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new Api.Refused(0, "interrupted");
            }
            Map<String, Object> t = postForm(String.valueOf(tokenEndpoint), poll);
            if (t.get("access_token") != null) {
                return String.valueOf(t.get("access_token"));
            }
            String error = String.valueOf(t.get("error"));
            if (error.equals("slow_down")) {
                interval += 5;
            } else if (!error.equals("authorization_pending")) {
                throw new Api.Refused(0, "sign-in failed: " + t.getOrDefault("error_description", error));
            }
        }
        throw new Api.Refused(0, "sign-in timed out: run 'sbp-ds login' again");
    }

    private static long number(Object v, long fallback) {
        return v instanceof Number n ? n.longValue() : fallback;
    }

    private Map<String, Object> getJson(String url) {
        return send(HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofSeconds(20)).GET().build());
    }

    private Map<String, Object> postForm(String url, Map<String, String> form) {
        String body = form.entrySet().stream()
                .map(e -> URLEncoder.encode(e.getKey(), StandardCharsets.UTF_8) + "=" + URLEncoder.encode(e.getValue(), StandardCharsets.UTF_8))
                .collect(Collectors.joining("&"));
        return send(HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofSeconds(20))
                .header("Content-Type", "application/x-www-form-urlencoded")
                .POST(HttpRequest.BodyPublishers.ofString(body)).build());
    }

    private Map<String, Object> send(HttpRequest req) {
        try {
            HttpResponse<String> r = http.send(req, HttpResponse.BodyHandlers.ofString());
            return Json.object(r.body());
        } catch (IOException e) {
            throw new Api.Refused(0, "cannot reach the identity provider: " + e.getMessage());
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new Api.Refused(0, "interrupted");
        } catch (IllegalArgumentException e) {
            throw new Api.Refused(0, "the identity provider did not answer with JSON");
        }
    }
}
