package com.sutherland.sbp.ds.core;

import java.util.List;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * What SBP-DS reads from a release pull request opened by the release workflow
 * (template/sbp-env-template/.github/workflows/release.yml): the environment, the release, the requester it states
 * and, when the control plane asked for it, the control plane's request ID. The control plane trusts only its own
 * record of who requested a release; the stated requester is for people reading the pull request.
 */
public record ReleasePull(int number, String environment, String release, String commit, String requester, String requestId) {

    private static final Pattern BRANCH = Pattern.compile("sbp-release/(dev|demo|prod|dr)/([0-9]+\\.[0-9]+\\.[0-9]+)-[0-9]+");
    private static final Pattern REQUESTED_BY = Pattern.compile("(?m)^- Requested by: (\\S.*?)\\s*$");
    private static final Pattern COMMIT = Pattern.compile("hub commit `([0-9a-f]{7,40})`");
    private static final Pattern REQUEST = Pattern.compile("(?m)^- SBP-DS request: ([0-9a-f-]{36})\\s*$");

    /** Empty when the pull request was not opened by the release workflow. */
    public static Optional<ReleasePull> of(int number, String headRef, String body, List<String> labels) {
        Matcher b = BRANCH.matcher(headRef == null ? "" : headRef);
        if (!b.matches()) {
            return Optional.empty();
        }
        String text = body == null ? "" : body;
        Matcher r = REQUESTED_BY.matcher(text);
        Matcher c = COMMIT.matcher(text);
        Matcher q = REQUEST.matcher(text);
        return Optional.of(new ReleasePull(number, b.group(1), b.group(2), c.find() ? c.group(1) : null,
                r.find() ? r.group(1) : null, q.find() ? q.group(1) : null));
    }
}
