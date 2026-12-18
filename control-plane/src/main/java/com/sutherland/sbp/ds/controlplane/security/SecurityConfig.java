package com.sutherland.sbp.ds.controlplane.security;

import com.sutherland.sbp.ds.controlplane.SbpDsProperties;
import java.net.URI;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.HttpMethod;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.core.GrantedAuthority;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.web.SecurityFilterChain;

/**
 * Sign-in is the bank's identity provider (Keycloak or Entra ID): the API takes its bearer tokens. Three roles, from
 * the token's roles claim: sbp-ds-viewer reads, sbp-ds-releaser asks for releases, sbp-ds-approver approves, rejects
 * and merges. Who may approve a given environment is decided again by the gates (env.yaml approvers, four eyes).
 */
@Configuration
public class SecurityConfig {

    public static final String VIEWER = "sbp-ds-viewer";
    public static final String RELEASER = "sbp-ds-releaser";
    public static final String APPROVER = "sbp-ds-approver";
    public static final Set<String> ROLES = Set.of(VIEWER, RELEASER, APPROVER);

    @Bean
    SecurityFilterChain api(HttpSecurity http, SbpDsProperties properties,
                            @Value("${spring.security.oauth2.resourceserver.jwt.issuer-uri}") String issuer) throws Exception {
        http.csrf(c -> c.disable())                       // bearer tokens only, no cookies
                .sessionManagement(s -> s.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
                // The console's page may reach only this server and the identity provider.
                .headers(h -> h.contentSecurityPolicy(c -> c.policyDirectives(contentSecurityPolicy(issuer))))
                .authorizeHttpRequests(a -> a
                        .requestMatchers("/actuator/health/**", "/actuator/info").permitAll()
                        // The web console's files and its sign-in settings (step 5); its data needs sign-in like the CLI's.
                        .requestMatchers(HttpMethod.GET, "/", "/index.html", "/favicon.svg", "/assets/**", "/console/config").permitAll()
                        .requestMatchers(HttpMethod.POST, "/api/banks/*/environments/*/releases").hasAuthority(RELEASER)
                        .requestMatchers(HttpMethod.POST, "/api/banks/*/clusters/*/infra-plans").hasAuthority(RELEASER)
                        .requestMatchers(HttpMethod.POST, "/api/banks/*/pulls/**").hasAuthority(APPROVER)
                        .requestMatchers(HttpMethod.GET, "/api/**").hasAnyAuthority(VIEWER, RELEASER, APPROVER)
                        .anyRequest().denyAll())
                .oauth2ResourceServer(o -> o.jwt(j -> j.jwtAuthenticationConverter(converter(properties.identity()))));
        return http.build();
    }

    static String contentSecurityPolicy(String issuer) {
        URI u = URI.create(issuer);
        String origin = u.getScheme() + "://" + u.getAuthority();
        return "default-src 'self'; connect-src 'self' " + origin + "; img-src 'self' data:; style-src 'self'; font-src 'self'; "
                + "frame-src " + origin + "; frame-ancestors 'none'; base-uri 'self'; form-action 'self' " + origin;
    }

    static JwtAuthenticationConverter converter(SbpDsProperties.Identity identity) {
        JwtAuthenticationConverter c = new JwtAuthenticationConverter();
        c.setPrincipalClaimName(identity.usernameClaim());
        c.setJwtGrantedAuthoritiesConverter(jwt -> authorities(jwt.getClaims(), identity.rolesClaim()));
        return c;
    }

    /** The SBP-DS roles found at a dotted claim path (roles, or realm_access.roles for Keycloak). */
    static Collection<GrantedAuthority> authorities(Map<String, Object> claims, String path) {
        Object v = claims;
        for (String part : path.split("\\.")) {
            v = v instanceof Map<?, ?> m ? m.get(part) : null;
        }
        List<GrantedAuthority> out = new ArrayList<>();
        if (v instanceof Collection<?> roles) {
            for (Object r : roles) {
                String role = String.valueOf(r);
                if (ROLES.contains(role)) {
                    out.add(new SimpleGrantedAuthority(role));
                }
            }
        }
        return out;
    }
}
