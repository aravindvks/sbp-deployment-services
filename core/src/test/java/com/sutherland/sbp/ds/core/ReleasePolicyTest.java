package com.sutherland.sbp.ds.core;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Instant;
import java.time.ZonedDateTime;
import java.time.ZoneId;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ReleasePolicyTest {

    static final ZoneId LONDON = ZoneId.of("Europe/London");
    // Tuesday 15 December 2026
    static final Instant TUE_23 = ZonedDateTime.of(2026, 12, 15, 23, 0, 0, 0, LONDON).toInstant();
    static final Instant WED_01 = ZonedDateTime.of(2026, 12, 16, 1, 30, 0, 0, LONDON).toInstant();
    static final Instant WED_03 = ZonedDateTime.of(2026, 12, 16, 3, 0, 0, 0, LONDON).toInstant();
    static final Instant MON_23 = ZonedDateTime.of(2026, 12, 14, 23, 0, 0, 0, LONDON).toInstant();
    static final Instant SUN_01 = ZonedDateTime.of(2026, 12, 20, 1, 0, 0, 0, LONDON).toInstant();

    static final Map<String, Object> WINDOW = Map.of("days", List.of("tue", "wed", "thu"), "from", "22:00", "to", "02:00",
            "timezone", "Europe/London");

    static EnvironmentRules env(String name, Map<String, Object> extra) {
        java.util.Map<String, Object> m = new java.util.HashMap<>(Map.of("cloud", "oci"));
        m.putAll(extra);
        return EnvironmentRules.from(name, m);
    }

    static EnvironmentRules prod() {
        return env("prod", Map.of("approvers", List.of("bank-change-manager", "sutherland-delivery-lead"),
                "changeWindows", List.of(WINDOW)));
    }

    @Test
    void overnightWindow() {
        ChangeWindow w = ChangeWindow.parse(WINDOW);
        assertTrue(w.contains(TUE_23));
        assertTrue(w.contains(WED_01), "Tuesday's window runs into Wednesday");
        assertFalse(w.contains(WED_03));
        assertFalse(w.contains(MON_23));
        assertFalse(w.contains(SUN_01), "Saturday is not a window day, so Sunday 01:00 is closed");
        assertEquals(TUE_23.minusSeconds(3600), w.nextOpening(MON_23));
    }

    @Test
    void sameDayWindow() {
        ChangeWindow w = ChangeWindow.parse(Map.of("days", List.of("mon"), "from", "09:00", "to", "17:00", "timezone", "UTC"));
        assertTrue(w.contains(Instant.parse("2026-12-14T09:00:00Z")));
        assertFalse(w.contains(Instant.parse("2026-12-14T17:00:00Z")));
    }

    @Test
    void badWindowsRefused() {
        assertThrows(IllegalArgumentException.class, () -> ChangeWindow.parse(Map.of("days", List.of("funday"), "from", "1:00",
                "to", "2:00", "timezone", "UTC")));
        assertThrows(IllegalArgumentException.class, () -> ChangeWindow.parse(Map.of("days", List.of("mon"), "from", "09:00",
                "to", "17:00", "timezone", "Mars/Olympus")));
    }

    @Test
    void devAllowsSelfApproval() {
        EnvironmentRules dev = env("dev", Map.of());
        assertTrue(ReleasePolicy.refuseApproval(dev, "asha", "asha").isEmpty());
        assertTrue(ReleasePolicy.decide(dev, "asha", List.of("asha"), TUE_23).mergeable());
        assertFalse(ReleasePolicy.decide(dev, "asha", List.of(), TUE_23).mergeable());
    }

    @Test
    void demoNeedsFourEyes() {
        EnvironmentRules demo = env("demo", Map.of());
        assertTrue(ReleasePolicy.refuseApproval(demo, "asha", "ASHA").isPresent(), "names compare without case");
        assertFalse(ReleasePolicy.decide(demo, "asha", List.of("asha"), TUE_23).mergeable());
        assertTrue(ReleasePolicy.decide(demo, "asha", List.of("ravi"), TUE_23).mergeable());
    }

    @Test
    void prodNeedsANamedApproverInsideAWindow() {
        EnvironmentRules prod = prod();
        assertTrue(ReleasePolicy.refuseApproval(prod, "bank-change-manager", "ravi").isPresent(), "not named");
        assertTrue(ReleasePolicy.refuseApproval(prod, "bank-change-manager", "bank-change-manager").isPresent(), "own request");
        assertTrue(ReleasePolicy.refuseApproval(prod, "bank-change-manager", "sutherland-delivery-lead").isEmpty());

        ReleasePolicy.Decision inside = ReleasePolicy.decide(prod, "bank-change-manager", List.of("sutherland-delivery-lead"), TUE_23);
        assertTrue(inside.mergeable(), inside.reasons().toString());

        ReleasePolicy.Decision outside = ReleasePolicy.decide(prod, "bank-change-manager", List.of("sutherland-delivery-lead"), WED_03);
        assertFalse(outside.mergeable());
        assertTrue(outside.waitingForWindow(), "approved, waiting only for the window");
        assertTrue(outside.windowOpens().isPresent());

        ReleasePolicy.Decision unapproved = ReleasePolicy.decide(prod, "bank-change-manager", List.of("ravi", "bank-change-manager"), TUE_23);
        assertFalse(unapproved.mergeable());
        assertFalse(unapproved.waitingForWindow());
    }

    @Test
    void unknownRequesterNeverMerges() {
        assertFalse(ReleasePolicy.decide(env("dev", Map.of()), null, List.of("asha"), TUE_23).mergeable());
    }

    @Test
    void plannedNeverMerges() {
        EnvironmentRules planned = env("prod", Map.of("planned", true, "approvers", List.of("a", "b")));
        assertTrue(ReleasePolicy.refuseApproval(planned, "a", "b").isPresent());
        assertFalse(ReleasePolicy.decide(planned, "a", List.of("b"), TUE_23).mergeable());
    }

    @Test
    void readsTheReleaseWorkflowsPullRequest() {
        String body = """
                Release 2026.12.2 to dev (hub commit `abcdef123456`).

                - Requested by: asha
                - Images and chart pushed in this run: true (false: already in the registry)
                - Release run: https://github.com/o/r/actions/runs/1
                - SBP-DS request: 0b3e5c1a-6f0e-4a8c-9d2b-1f2e3d4c5b6a
                """;
        ReleasePull p = ReleasePull.of(7, "sbp-release/dev/2026.12.2-123", body, List.of()).orElseThrow();
        assertEquals("dev", p.environment());
        assertEquals("2026.12.2", p.release());
        assertEquals("abcdef123456", p.commit());
        assertEquals("asha", p.requester());
        assertEquals("0b3e5c1a-6f0e-4a8c-9d2b-1f2e3d4c5b6a", p.requestId());
        assertTrue(ReleasePull.of(8, "feature/x", body, List.of()).isEmpty());
    }

    @Test
    void versionsOrderNumerically() {
        assertTrue(Versions.ORDER.compare("2026.12.10", "2026.12.9") > 0);
        assertThrows(IllegalArgumentException.class, () -> Versions.requireRelease("2026.12.02"));
        assertThrows(IllegalArgumentException.class, () -> Versions.requireCommit("ABCDEF1"));
    }

    @Test
    void jsonRoundTrip() {
        Map<String, Object> m = Json.object("{\"a\": [1, 2.50, true, null], \"b\": \"x\\\"y\\u00e9\", \"c\": {}}");
        assertEquals("2.50", ((java.math.BigDecimal) ((List<?>) m.get("a")).get(1)).toPlainString(), "numbers stay exact");
        assertEquals("x\"y\u00e9", m.get("b"));
        assertEquals(m, Json.object(Json.write(m)));
        assertThrows(IllegalArgumentException.class, () -> Json.parse("{\"a\": }"));
    }
}
