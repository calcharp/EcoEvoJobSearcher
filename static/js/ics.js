(function () {
  function pad(n) {
    return String(n).padStart(2, "0");
  }

  function formatUtcStamp(d) {
    return (
      d.getUTCFullYear() +
      pad(d.getUTCMonth() + 1) +
      pad(d.getUTCDate()) +
      "T" +
      pad(d.getUTCHours()) +
      pad(d.getUTCMinutes()) +
      pad(d.getUTCSeconds()) +
      "Z"
    );
  }

  function parseDateOnly(raw) {
    const m = String(raw || "").match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!m) return null;
    return { y: Number(m[1]), mo: Number(m[2]), d: Number(m[3]) };
  }

  function nextDay(y, mo, d) {
    const dt = new Date(Date.UTC(y, mo - 1, d));
    dt.setUTCDate(dt.getUTCDate() + 1);
    return {
      y: dt.getUTCFullYear(),
      mo: dt.getUTCMonth() + 1,
      d: dt.getUTCDate(),
    };
  }

  function formatDateValue(parts) {
    return `${parts.y}${pad(parts.mo)}${pad(parts.d)}`;
  }

  function escapeText(value) {
    return String(value || "")
      .replace(/\\/g, "\\\\")
      .replace(/\n/g, "\\n")
      .replace(/,/g, "\\,")
      .replace(/;/g, "\\;");
  }

  function normalizeHttpUrl(raw) {
    if (raw == null) return null;
    const original = String(raw);
    if (/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/.test(original)) return null;
    let text = original.trim();
    if (!text || (text.match(/:\/\//g) || []).length > 1) return null;
    if (/https?:\/\/\S+\s*https?:\/\//.test(text)) return null;
    if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(text)) {
      if (text.startsWith("//")) text = "https:" + text;
      else if (/^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(\/|$)/.test(text)) text = "https://" + text;
      else return null;
    }
    try {
      const u = new URL(text);
      if (u.protocol !== "http:" && u.protocol !== "https:") return null;
      return u.toString();
    } catch (_) {
      return null;
    }
  }

  function foldLine(line) {
    // RFC 5545: fold at 75 octets; approximate with UTF-8 byte length
    const encoder = new TextEncoder();
    let out = "";
    let current = "";
    for (const ch of line) {
      const trial = current + ch;
      if (encoder.encode(trial).length > 75) {
        out += current + "\r\n ";
        current = ch;
      } else {
        current = trial;
      }
    }
    return out + current;
  }

  function jobDeadlineParts(job) {
    const days = job.days_until;
    if (days != null && days < 0) return null;
    return parseDateOnly(job.apply_by);
  }

  function buildDeadlineCalendar(jobs, opts = {}) {
    const base = opts.baseUrl || (typeof JobBoardsBase !== "undefined" ? JobBoardsBase : "./");
    const origin = opts.origin || "https://calebcharpentier.com";
    const now = formatUtcStamp(new Date());
    const events = [];
    let skippedNoDeadline = 0;
    let skippedExpired = 0;

    for (const job of jobs || []) {
      const days = job.days_until;
      if (days != null && days < 0) {
        skippedExpired += 1;
        continue;
      }
      const start = jobDeadlineParts(job);
      if (!start) {
        skippedNoDeadline += 1;
        continue;
      }
      const end = nextDay(start.y, start.mo, start.d);
      const title = job.subject_area || job.title || "Job";
      const summary = `Apply — ${title}`;
      const detailUrl =
        typeof JobBoardsJobUrl === "function"
          ? JobBoardsJobUrl(job.id)
          : `${base}job.html?id=${encodeURIComponent(job.id)}`;
      const absDetail = detailUrl.startsWith("http")
        ? detailUrl
        : new URL(detailUrl, origin + "/EcoEvoJobSearcher/").toString();
      const applyUrl = normalizeHttpUrl(job.url);
      const descParts = [
        title,
        job.institution,
        job.location,
        job.rank_or_pi || job.position_type,
        job.apply_by ? `Deadline: ${job.apply_by}` : null,
        `Details: ${absDetail}`,
        applyUrl ? `Application: ${applyUrl}` : null,
        (job.sources || [job.source]).filter(Boolean).join(", "),
      ].filter(Boolean);

      const lines = [
        "BEGIN:VEVENT",
        `UID:ecoevo-job-${job.id}@calebcharpentier.com`,
        `DTSTAMP:${now}`,
        `DTSTART;VALUE=DATE:${formatDateValue(start)}`,
        `DTEND;VALUE=DATE:${formatDateValue(end)}`,
        `SUMMARY:${escapeText(summary)}`,
        `DESCRIPTION:${escapeText(descParts.join("\n"))}`,
        `URL:${absDetail}`,
        "END:VEVENT",
      ];
      events.push(lines.map(foldLine).join("\r\n"));
    }

    const body = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//Eco & Evo Jobs//Deadlines//EN",
      "CALSCALE:GREGORIAN",
      "METHOD:PUBLISH",
      ...events,
      "END:VCALENDAR",
      "",
    ].join("\r\n");

    return {
      ics: body,
      eventCount: events.length,
      skippedNoDeadline,
      skippedExpired,
    };
  }

  function downloadIcs(jobs, filename) {
    const result = buildDeadlineCalendar(jobs);
    if (!result.eventCount) return result;
    const blob = new Blob([result.ics], { type: "text/calendar;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download =
      typeof filename === "string" && filename
        ? filename
        : `eco-evo-deadlines-${new Date().toISOString().slice(0, 10)}.ics`;
    a.click();
    URL.revokeObjectURL(url);
    return result;
  }

  window.JobBoardsIcs = {
    buildDeadlineCalendar,
    downloadIcs,
    parseDateOnly,
  };
})();
