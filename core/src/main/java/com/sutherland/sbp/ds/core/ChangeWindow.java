package com.sutherland.sbp.ds.core;

import java.time.DayOfWeek;
import java.time.Instant;
import java.time.LocalTime;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.format.TextStyle;
import java.util.EnumSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * A change window from env.yaml {@code changeWindows}: the days it opens on, its start and end, and its time zone.
 * A window whose end is before its start closes the next day (Tuesday 22:00 to 02:00 runs into Wednesday).
 */
public record ChangeWindow(Set<DayOfWeek> days, LocalTime from, LocalTime to, ZoneId zone) {

    public ChangeWindow {
        if (days == null || days.isEmpty()) {
            throw new IllegalArgumentException("a change window needs at least one day");
        }
        if (from.equals(to)) {
            throw new IllegalArgumentException("a change window's from and to must differ");
        }
        days = Set.copyOf(days);
    }

    /** One entry of env.yaml {@code changeWindows}: {@code {days: [tue], from: "22:00", to: "02:00", timezone: Europe/London}}. */
    public static ChangeWindow parse(Map<?, ?> m) {
        Object days = m.get("days");
        if (!(days instanceof List<?> list) || list.isEmpty()) {
            throw new IllegalArgumentException("changeWindows: days must be a list like [tue, wed]");
        }
        Set<DayOfWeek> parsed = EnumSet.noneOf(DayOfWeek.class);
        for (Object d : list) {
            parsed.add(day(String.valueOf(d)));
        }
        try {
            return new ChangeWindow(parsed, LocalTime.parse(String.valueOf(m.get("from"))),
                    LocalTime.parse(String.valueOf(m.get("to"))), ZoneId.of(String.valueOf(m.get("timezone"))));
        } catch (RuntimeException e) {
            throw new IllegalArgumentException("changeWindows: from and to must be HH:MM, timezone an IANA zone: " + e.getMessage());
        }
    }

    static DayOfWeek day(String s) {
        String k = s.trim().toLowerCase(Locale.ROOT);
        for (DayOfWeek d : DayOfWeek.values()) {
            if (d.name().toLowerCase(Locale.ROOT).startsWith(k) && k.length() >= 3) {
                return d;
            }
        }
        throw new IllegalArgumentException("changeWindows: unknown day '" + s + "' (use mon, tue, wed, thu, fri, sat, sun)");
    }

    private boolean overnight() {
        return to.isBefore(from);
    }

    /** Whether the window is open at this instant. */
    public boolean contains(Instant at) {
        ZonedDateTime t = at.atZone(zone);
        LocalTime time = t.toLocalTime();
        if (!overnight()) {
            return days.contains(t.getDayOfWeek()) && !time.isBefore(from) && time.isBefore(to);
        }
        boolean lateOnStartDay = days.contains(t.getDayOfWeek()) && !time.isBefore(from);
        boolean earlyNextDay = days.contains(t.getDayOfWeek().minus(1)) && time.isBefore(to);
        return lateOnStartDay || earlyNextDay;
    }

    /** The next time the window opens after this instant (within a week). */
    public Instant nextOpening(Instant after) {
        ZonedDateTime t = after.atZone(zone);
        for (int i = 0; i <= 7; i++) {
            ZonedDateTime day = t.toLocalDate().plusDays(i).atTime(from).atZone(zone);
            if (days.contains(day.getDayOfWeek()) && day.toInstant().isAfter(after)) {
                return day.toInstant();
            }
        }
        throw new IllegalStateException("unreachable: a window opens at least once a week");
    }

    @Override
    public String toString() {
        String d = days.stream().sorted().map(x -> x.getDisplayName(TextStyle.SHORT, Locale.UK)).collect(Collectors.joining(", "));
        return d + " " + from + "-" + to + (overnight() ? " (next day)" : "") + " " + zone;
    }
}
