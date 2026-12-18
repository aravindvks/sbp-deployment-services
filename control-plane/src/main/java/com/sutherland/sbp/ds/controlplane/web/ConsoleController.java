package com.sutherland.sbp.ds.controlplane.web;

import com.sutherland.sbp.ds.controlplane.SbpDsProperties;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

/**
 * What the web console needs before sign-in: which identity provider and client to use. Public, and holds no
 * secret (the console is a public client).
 */
@RestController
public class ConsoleController {

    public record ConsoleConfig(String issuer, String clientId, String scope) {
    }

    private final ConsoleConfig config;

    public ConsoleController(SbpDsProperties properties,
                             @Value("${spring.security.oauth2.resourceserver.jwt.issuer-uri}") String issuer) {
        this.config = new ConsoleConfig(issuer, properties.console().clientId(), properties.console().scope());
    }

    @GetMapping("/console/config")
    public ConsoleConfig config() {
        return config;
    }
}
