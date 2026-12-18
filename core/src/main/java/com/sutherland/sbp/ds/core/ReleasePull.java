package com.sutherland.sbp.ds.core;

import java.util.List;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * What SBP-DS reads from a pull request opened by one of its workflows in a bank's environments repository: a release
 * (template .github/workflows/release.yml, branch sbp-release/&lt;env&gt;/&lt;release&gt;-&lt;run&gt;) or an infrastructure plan
 * (.github/workflows/terraform.yml, branch sbp-infra/&lt;cluster&gt;/&lt;run&gt;). The control plane trusts only its own
 * record of who asked (the request ID); the stated requester is for people reading the pull request.
 */
public record ReleasePull(int number, Kind kind, String environment, String cluster, String release, String commit,
                          String requester, String requestId, int destroys, int protectedDestroys) {

    public enum Kind { RELEASE, INFRA }

    private static final Pattern RELEASE_BRANCH = Pattern.compile("sbp-release/(dev|demo|prod|dr)/([0-9]+\\.[0-9]+\\.[0-9]+)-[0-9]+");
    private static final Pattern INFRA_BRANCH = Pattern.compile("sbp-infra/([a-z0-9][a-z0-9-]{0,30})/[0-9]+");
    private static final Pattern REQUESTED_BY = Pattern.compile("(?m)^- Requested by: (\\S.*?)\\s*$");
    private static final Pattern COMMIT = Pattern.compile("hub commit `([0-9a-f]{7,40})`");
    private static final Pattern REQUEST = Pattern.compile("(?m)^- SBP-DS request: ([0-9a-f-]{36})\\s*$");
    private static final Pattern DESTROYS = Pattern.compile("(?m)^- Deletes or replaces: ([0-9]+)\\s*$");
    private static final Pattern PROTECTED = Pattern.compile("(?m)^- Protected deletes or replaces: ([0-9]+)\\s*$");

    /** Empty when the pull request was not opened by SBP-DS's release or Terraform workflow. */
    public static Optional<ReleasePull> of(int number, String headRef, String body, List<String> labels) {
        String ref = headRef == null ? "" : headRef;
        String text = body == null ? "" : body;
        Matcher r = RELEASE_BRANCH.matcher(ref);
        if (r.matches()) {
            return Optional.of(new ReleasePull(number, Kind.RELEASE, r.group(1), null, r.group(2), find(COMMIT, text),
                    find(REQUESTED_BY, text), find(REQUEST, text), 0, 0));
        }
        Matcher i = INFRA_BRANCH.matcher(ref);
        if (i.matches()) {
            // Unreadable counts are taken as the worst case: two approvers.
            String d = find(DESTROYS, text);
            String p = find(PROTECTED, text);
            return Optional.of(new ReleasePull(number, Kind.INFRA, null, i.group(1), null, null, find(REQUESTED_BY, text),
                    find(REQUEST, text), d == null ? 1 : Integer.parseInt(d), p == null ? 1 : Integer.parseInt(p)));
        }
        return Optional.empty();
    }

    private static String find(Pattern p, String text) {
        Matcher m = p.matcher(text);
        return m.find() ? m.group(1) : null;
    }
}
