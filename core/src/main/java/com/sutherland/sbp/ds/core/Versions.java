package com.sutherland.sbp.ds.core;

import java.util.Comparator;
import java.util.regex.Pattern;

/** Release versions and hub commits, with the generator's rules (generator/generate.py SEMVER, release.py COMMIT). */
public final class Versions {

    public static final Pattern RELEASE = Pattern.compile("(0|[1-9]\\d*)\\.(0|[1-9]\\d*)\\.(0|[1-9]\\d*)");
    public static final Pattern COMMIT = Pattern.compile("[0-9a-f]{7,40}");

    /** Orders releases numerically: 2026.12.10 after 2026.12.9. */
    public static final Comparator<String> ORDER = Comparator.comparing(Versions::parts, (a, b) -> {
        for (int i = 0; i < 3; i++) {
            int c = Long.compare(a[i], b[i]);
            if (c != 0) {
                return c;
            }
        }
        return 0;
    });

    private Versions() {
    }

    public static void requireRelease(String v) {
        if (v == null || !RELEASE.matcher(v).matches()) {
            throw new IllegalArgumentException("release must be a version like 2026.12.2 (no leading zeros)");
        }
    }

    public static void requireCommit(String c) {
        if (c == null || !COMMIT.matcher(c).matches()) {
            throw new IllegalArgumentException("commit must be the hub's git SHA (7 to 40 lower-case hex characters)");
        }
    }

    private static long[] parts(String v) {
        requireRelease(v);
        String[] p = v.split("\\.");
        return new long[] {Long.parseLong(p[0]), Long.parseLong(p[1]), Long.parseLong(p[2])};
    }
}
