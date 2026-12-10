// Live updates: the htmx SSE extension owns the EventSource; this file decides which fragment to
// refetch for each event (no HTML travels over SSE) and reconnects when a phone wakes up.
(function () {
  "use strict";

  var KINDS = [
    "project.created", "project.updated", "project.deleted", "project.pulse_set",
    "task.created", "task.updated", "task.stage_changed", "task.reordered",
    "task.archived", "task.unarchived", "task.purged",
    "report.added", "decision.added", "task.session_bound", "task.session_unbound",
    "task.tracker_unlogged", "session.seen", "session.status_changed", "session.alias_added",
    "session.no_live_on", "session.no_live_off",
    "comment.added", "comment.delivered", "comment.read",
    "environment.created", "environment.updated", "environment.deleted",
    "environment.access_added", "environment.access_updated", "environment.access_removed",
    "environment.proposed", "environment.proposal_accepted", "environment.proposal_rejected",
    "policy.updated", "policy.proposed", "policy.proposal_accepted", "policy.proposal_rejected",
    "policy.proposal_reopened",
    "rules.updated", "rules.proposed", "rules.proposal_accepted", "rules.proposal_rejected",
    "rules.notice_read", "filter.saved", "filter.deleted",
    "live.action",
    "review.step_added", "review.step_updated", "review.step_removed", "review.step_accepted",
    "review.step_rejected", "attachment.added", "attachment.updated", "attachment.removed",
    "plan.set", "plan.step_added", "plan.step_moved", "plan.step_updated", "plan.accepted",
    "session.todo_updated",
    "session.message", "session.launched", "session.surface_set", "session.terminal_opened",
    "document.updated", "document.deleted", "memory.added", "memory.updated", "block.updated",
    "annotation.added", "annotation.updated", "annotation.removed", "annotation.replied",
    "backlog.added", "backlog.updated", "backlog.planned",
    "concurrency.over", "inbox.worktrees_seen",
    "question.asked", "question.answered", "question.defaulted", "question.delivered",
    "question.withdrawn", "question.overdue",
    "approval.requested", "approval.decided", "approval.used", "approval.expired",
    "timelog.marked", "timelog.fixed", "timelog.removed", "worklog.added"
  ];
  // Events that can change what the Inbox lists (and its count in the sidebar).
  var INBOX_KINDS = [
    "task.created", "task.updated", "task.stage_changed", "task.tracker_unlogged",
    "task.archived", "task.unarchived", "task.purged", "project.deleted",
    "session.seen", "session.status_changed", "comment.added", "comment.delivered", "comment.read",
    "policy.proposed", "policy.proposal_accepted", "policy.proposal_rejected",
    "policy.proposal_reopened",
    "rules.updated", "rules.notice_read", "rules.proposed", "rules.proposal_accepted",
    "rules.proposal_rejected",
    "review.step_added", "review.step_updated", "review.step_removed", "review.step_accepted",
    "review.step_rejected",
    "backlog.added", "backlog.updated", "backlog.planned",
    "concurrency.over", "inbox.worktrees_seen",
    "question.asked", "question.answered", "question.defaulted", "question.withdrawn",
    "approval.requested", "approval.decided", "approval.expired"
  ];
  var SESSION_KINDS = [
    "session.seen", "session.status_changed", "session.alias_added",
    "session.no_live_on", "session.no_live_off",
    "task.session_bound", "task.session_unbound"
  ];
  var DOCS_KINDS = [
    "document.updated", "document.deleted", "decision.added", "memory.added", "memory.updated",
    "project.pulse_set"
  ];
  // The day time log: a mark changes the time of the cards in `keys`, on any board.
  function isTimelog(kind) { return kind.indexOf("timelog.") === 0; }
  var live = null;
  var lastId = 0;
  var source = null;
  var pending = new Set();
  var flushTimer = null;

  function setStatus(state) {
    var el = document.getElementById("live-status");
    if (!el) return;
    el.dataset.state = state;
    var label = el.querySelector(".live-label");
    if (label) label.textContent = state;
  }

  // Each new EventSource resumes from the newest id seen. The browser's own retry sends the
  // Last-Event-ID header; a fresh EventSource cannot, so the id goes into the query instead.
  function withLastId(url) {
    var u = new URL(url, window.location.origin);
    u.searchParams.delete("r");
    u.searchParams.set("last_event_id", String(lastId));
    return u.pathname + u.search;
  }

  // A reload would take the open viewer, and a send under way, with it: it waits for the close.
  var staleBehindViewer = false;
  function reloadPage() {
    if (viewer && viewer.open) {
      staleBehindViewer = true;
      return;
    }
    window.location.reload();
  }

  function createEventSource(url) {
    var es = new EventSource(withLastId(url));
    KINDS.forEach(function (kind) { es.addEventListener(kind, onMessage); });
    es.addEventListener("resync", reloadPage);
    es.addEventListener("open", function () { setStatus("live"); });
    es.addEventListener("error", function () { setStatus("offline"); });
    source = es;
    return es;
  }

  function queue(el) {
    if (!el) return;
    pending.add(el);
    if (flushTimer === null) {
      flushTimer = window.setTimeout(function flush() {
        // A refetch under a card being dragged would take the card away mid-drag.
        if (window.relaybayBoard && window.relaybayBoard.busy()) {
          flushTimer = window.setTimeout(flush, 250);
          return;
        }
        flushTimer = null;
        pending.forEach(function (target) {
          if (!document.body.contains(target)) return;
          // A card whose column is refetched anyway would be swapped twice.
          var col = target.closest(".col");
          if (col && col !== target && pending.has(col)) return;
          // Not bubbling: a nested panel's refresh must not reach the `.task-view` around it,
          // which would refetch the whole view (and a half-typed answer in it) as well.
          target.dispatchEvent(new CustomEvent("rb:refresh", { bubbles: false }));
        });
        pending.clear();
      }, 50);
    }
  }

  // Hook status events come every few seconds per working session: lists that react to them
  // are refetched at most once per THROTTLE_MS (the last event in the window still counts).
  var THROTTLE_MS = 2000;
  var throttled = new Map();
  function queueThrottled(el) {
    if (!el || throttled.has(el.id)) return;
    throttled.set(el.id, window.setTimeout(function () {
      throttled.delete(el.id);
      var target = document.getElementById(el.id);
      // The Inbox may hold an answer begun while this refresh waited.
      if (target && target.id === "inbox") {
        var name = target.id;
        unlessAnswering(target, name, function () { queue(document.getElementById(name)); });
      } else {
        queue(target);
      }
    }, THROTTLE_MS));
  }

  // Activity and Audit: prepend the events newer than the newest row shown, with the page's
  // filters.
  var activityBusy = false;
  var activityAgain = false;
  function prependActivity(list) {
    if (activityBusy) { activityAgain = true; return; }
    var first = list.querySelector("[data-id]");
    var newest = first ? first.dataset.id : list.dataset.newest;
    var filters = list.dataset.filters;
    activityBusy = true;
    htmx.ajax("GET", list.dataset.fragment + "?after=" + encodeURIComponent(newest || "0") +
      (filters ? "&" + filters : ""), { target: list, swap: "afterbegin" }).finally(function () {
      activityBusy = false;
      var empty = document.querySelector(".activity-empty");
      if (empty && list.querySelector("[data-id]")) empty.remove();
      if (activityAgain) { activityAgain = false; prependActivity(list); }
    });
  }

  function column(stage) { return stage ? document.getElementById("col-" + stage) : null; }
  // A change that touches the done column can move a card into or out of the Archive column.
  function touchesDone(data) {
    return data.stage === "done" || data.from === "done" || data.to === "done" ||
      data.kind === "task.archived" || data.kind === "task.unarchived";
  }
  function thread(key) { return key ? document.getElementById("comments-" + key) : null; }
  function isComment(kind) { return kind.indexOf("comment.") === 0; }
  function isReview(kind) {
    return kind.indexOf("review.") === 0 || kind.indexOf("attachment.") === 0;
  }
  function reviewPanel(key) { return key ? document.getElementById("review-" + key) : null; }
  // Plan events and the bound agent's todo changes refetch the Plan panel.
  function isPlan(kind) { return kind.indexOf("plan.") === 0 || kind === "session.todo_updated"; }
  function planPanel(key) { return key ? document.getElementById("plan-" + key) : null; }
  // Question events refetch the card's questions, unless an answer is being typed.
  function isQuestion(kind) { return kind.indexOf("question.") === 0; }
  // Approval events refetch the card's approvals the same way: a half-typed line is held.
  function isApproval(kind) { return kind.indexOf("approval.") === 0; }
  var DRAFT_FIELDS = ".question-answer textarea, .approval-decide input[name=text]";
  var DRAFT_FORMS = ".question-answer, .approval-decide";
  function answerDraft(root) {
    return Array.prototype.some.call(root.querySelectorAll(DRAFT_FIELDS),
      function (f) { return f.value.trim(); });
  }
  // Refreshes that would swap away a half-typed answer wait, by name, until it is sent or
  // emptied; then each runs once.
  var heldForAnswer = new Map();
  function unlessAnswering(root, name, refresh) {
    if (answerDraft(root)) heldForAnswer.set(name, refresh); else refresh();
  }
  function releaseHeld() {
    if (answerDraft(document)) return;
    var held = Array.from(heldForAnswer.values());
    heldForAnswer.clear();
    held.forEach(function (refresh) { refresh(); });
  }
  document.addEventListener("focusout", function (event) {
    if (event.target.closest && event.target.closest(DRAFT_FORMS)) releaseHeld();
  });
  document.addEventListener("input", function (event) {
    var field = event.target;
    if (field.closest && field.closest(DRAFT_FORMS) && !field.value.trim()) releaseHeld();
  });
  document.addEventListener("htmx:afterSettle", function (event) {
    if (heldForAnswer.size && event.target.closest &&
        (event.target.closest(".questions, .approvals") || event.target.id === "inbox")) {
      releaseHeld();
    }
  });
  // The `/` day panel is not swapped while its form has the focus or typed text; the refresh
  // waits until the form is left (or sent: its own answer swaps the panel).
  var daylogHeld = false;
  function daylogBusy(daylog) {
    var form = daylog.querySelector(".daylog-form");
    if (!form) return false;
    return form.contains(document.activeElement) ||
      Array.prototype.some.call(form.querySelectorAll("input[type=text]"),
        function (f) { return f.value.trim(); });
  }
  function daylogRunning() {
    var daylog = document.getElementById("daylog");
    return !!(daylog && daylog.querySelector("[data-running]"));
  }
  function queueDaylog(throttled) {
    var daylog = document.getElementById("daylog");
    if (!daylog) return;
    if (daylogBusy(daylog)) { daylogHeld = true; return; }
    if (throttled) queueThrottled(daylog); else queue(daylog);
  }
  document.addEventListener("focusout", function (event) {
    if (!daylogHeld || !event.target.closest || !event.target.closest(".daylog-form")) return;
    // The focus lands on its next element only after focusout.
    window.setTimeout(function () {
      var daylog = document.getElementById("daylog");
      if (daylogHeld && daylog && !daylogBusy(daylog)) {
        daylogHeld = false;
        queue(daylog);
      }
    }, 0);
  });
  document.addEventListener("htmx:afterSettle", function (event) {
    if (event.target.id === "daylog") daylogHeld = false;
  });
  // Checked again when the refresh fires (a throttled one waits 2 s): the panel's own refetch
  // is cancelled while its form is in use; its form's own requests go through.
  document.addEventListener("htmx:beforeRequest", function (event) {
    var elt = event.detail && event.detail.elt;
    if (!elt || elt.id !== "daylog" || !daylogBusy(elt)) return;
    event.preventDefault();
    daylogHeld = true;
  });
  // The session card leaves out an empty block (its questions, approvals, unread replies, plan):
  // an event that may fill one refetches the whole view, unless an answer is being typed in it.
  function queueView(key) {
    var view = key ? document.getElementById("view-" + key) : null;
    if (view) {
      unlessAnswering(view, "view-" + key, function () {
        queue(document.getElementById("view-" + key));
      });
    }
  }
  function queueQuestions(key) {
    var panel = key ? document.getElementById("questions-" + key) : null;
    if (panel) {
      unlessAnswering(panel, "questions-" + key, function () {
        queue(document.getElementById("questions-" + key));
      });
    } else {
      queueView(key);
    }
  }
  function queueApprovals(key) {
    var panel = key ? document.getElementById("approvals-" + key) : null;
    if (panel) {
      unlessAnswering(panel, "approvals-" + key, function () {
        queue(document.getElementById("approvals-" + key));
      });
    } else {
      queueView(key);
    }
  }
  // A review panel is refetched only while none of its comment boxes holds text.
  function queueReview(key) {
    var panel = reviewPanel(key);
    if (!panel) return;
    var typing = Array.prototype.some.call(panel.querySelectorAll("textarea"), function (f) {
      return f.value.trim();
    });
    if (typing) panel.dataset.stale = "1"; else queue(panel);
  }
  function card(key) { return key ? document.getElementById("card-" + key) : null; }
  // With a filter on the board a changed task may leave or enter the view: its column decides,
  // a refetched card would stay on the board whatever it now says.
  function changed(key, stage) {
    var board = document.getElementById("board");
    return (board && board.dataset.filtered) ? column(stage) : (card(key) || column(stage));
  }

  function onMessage(event) {
    var id = parseInt(event.lastEventId, 10);
    if (!isNaN(id) && id > lastId) lastId = id;
    var data = {};
    try { data = JSON.parse(event.data); } catch (e) { return; }

    if (INBOX_KINDS.indexOf(data.kind) !== -1) {
      queueThrottled(document.getElementById("inbox-badge"));
      var inbox = document.getElementById("inbox");
      if (inbox) {
        unlessAnswering(inbox, "inbox", function () {
          queueThrottled(document.getElementById("inbox"));
        });
      }
    }
    if (data.kind === "task.stage_changed") notifyAcceptance(data);
    if (data.kind === "plan.accepted" && window.relaybayBoard) {
      window.relaybayBoard.planAccepted(data.key);
    }
    // The backlog page: only its list is live; the add form stays as the user left it.
    var backlogList = document.getElementById("backlog");
    if (backlogList) {
      if (data.kind.indexOf("backlog.") === 0 &&
          (!live.dataset.project || data.project === live.dataset.project)) {
        queue(backlogList);
      }
      return;
    }
    // Markup changes only the open viewer; the comment that may follow has its own event.
    if (data.kind.indexOf("annotation.") === 0) {
      if (viewer && viewer.open) window.relaybayAnnotate.onEvent(data);
      return;
    }

    // The task page: comment events refetch the thread; other changes of its own task reload
    // the page (not every hook status of its session, which comes every few seconds while it
    // works), or only refetch the details while a comment is being written.
    if (live.dataset.task) {
      // A hook status comes every few seconds while the session works: only the view (with its
      // state line) is refetched, never the page.
      // A rename (session.seen) shows the new name in the same state line.
      if (data.kind === "session.status_changed" || data.kind === "session.terminal_opened" ||
          data.kind === "session.seen") {
        if ((data.keys || []).indexOf(live.dataset.task) !== -1) {
          unlessAnswering(document, "task-state", function () {
            queue(document.querySelector(".task-view"));
          });
        }
        return;
      }
      if (isTimelog(data.kind)) {
        if ((data.keys || []).indexOf(live.dataset.task) !== -1) {
          unlessAnswering(document, "task-time", function () {
            queue(document.querySelector(".task-view"));
          });
        }
        return;
      }
      if (data.key !== live.dataset.task) return;
      if (isComment(data.kind)) {
        queue(thread(data.key));
        queueReview(data.key);  // a review step shows its own conversation
        queueView(data.key);  // its unread replies
      } else if (isReview(data.kind)) {
        queueReview(data.key);
      } else if (isPlan(data.kind)) {
        queue(planPanel(data.key));
        queueView(data.key);  // its plan block
      } else if (isQuestion(data.kind)) {
        queueQuestions(data.key);
      } else if (isApproval(data.kind)) {
        queueApprovals(data.key);
      } else {
        unlessAnswering(document, "task-page", function () {
          if (commentDraft(document)) {
            queue(document.querySelector(".task-view"));  // the comment thread is inside it
          } else {
            reloadPage();
          }
        });
      }
      return;
    }

    var projects = document.getElementById("projects");
    if (projects) {
      queue(projects);
      // The project rows show today's time: while a span runs the panel follows them.
      if (isTimelog(data.kind)) queueDaylog(false);
      else if (daylogRunning()) queueDaylog(true);
      return;
    }
    var sessions = document.getElementById("sessions");
    if (sessions) {
      if (SESSION_KINDS.indexOf(data.kind) !== -1) queueThrottled(sessions);
      return;
    }
    var journal = document.getElementById("journal");
    if (journal && data.kind === "live.action") queueThrottled(journal);
    // Settings → Policy: only the proposals list is live.
    var policyProposals = document.getElementById("policy-proposals");
    if (policyProposals) {
      if (data.kind.indexOf("policy.propos") === 0) queue(policyProposals);
      return;
    }
    // Settings → Rules: the same.
    var ruleProposals = document.getElementById("rule-proposals");
    if (ruleProposals) {
      if (data.kind.indexOf("rules.propos") === 0) queue(ruleProposals);
      return;
    }
    // Docs & rules: documents, decisions and notes are live; block forms and search results
    // stay as the user left them. Global notes and blocks carry no project.
    var docsLive = document.getElementById("docs-live");
    if (docsLive) {
      if (DOCS_KINDS.indexOf(data.kind) !== -1 &&
          (!data.project || data.project === live.dataset.project)) {
        queue(docsLive);
      }
      return;
    }
    var audit = document.getElementById("audit");
    if (audit) {
      if (audit.dataset.live && (data.kind === "live.action" || (audit.dataset.changes &&
          /^(policy\.|environment\.|session\.no_live_|question\.|approval\.|task\.(un)?archived$|timelog\.(fixed|removed)$)/.test(data.kind)))) {
        prependActivity(audit);
      }
      return;
    }
    var activity = document.getElementById("activity");
    if (activity) {
      if (activity.dataset.live) prependActivity(activity);
      return;
    }
    if (!document.getElementById("board")) return;
    // Before the project filter: a switch moves time from a card of one project to another's.
    if (isTimelog(data.kind)) {
      (data.keys || []).forEach(function (key) { queue(card(key)); });
      if (dialog && dialog.open && (data.keys || []).indexOf(dialog.dataset.key) !== -1) {
        refreshDialog();
      }
      return;
    }
    // Every page listens to all projects (the Inbox count); the board only to its own.
    if (data.project !== live.dataset.project) return;
    if ((data.kind === "session.status_changed" || data.kind === "session.terminal_opened" ||
         data.kind === "session.seen") &&
        dialog && dialog.open &&
        (data.keys || []).indexOf(dialog.dataset.key) !== -1) {
      unlessAnswering(dialog, "dialog-state", function () {
        if (dialog.open) queue(dialog.querySelector(".task-view"));  // the state line
      });
    }
    if (data.key && dialog && dialog.open && data.key === dialog.dataset.key) {
      if (isComment(data.kind)) { queue(thread(data.key)); queueReview(data.key); queueView(data.key); }
      else if (isReview(data.kind)) queueReview(data.key);
      else if (isPlan(data.kind)) { queue(planPanel(data.key)); queueView(data.key); }
      else if (isQuestion(data.kind)) queueQuestions(data.key);
      else if (isApproval(data.kind)) queueApprovals(data.key);
      else refreshDialog();
    }
    if (isQuestion(data.kind) || isApproval(data.kind)) return;
    if (isReview(data.kind) || isPlan(data.kind)) {
      // The card shows the plan's steps, not the agent's todo.
      if (data.kind !== "session.todo_updated") queue(card(data.key) || column(data.stage));
      return;
    }

    switch (data.kind) {
      case "task.created":
        queue(column(data.stage));
        break;
      case "task.stage_changed":
        queue(column(data.from));
        queue(column(data.to));
        // The cards it blocks show its stage in a chip, wherever they stand.
        document.querySelectorAll(".blocked-chip[data-blocker]").forEach(function (chip) {
          if (chip.dataset.blocker === data.key) queue(chip.closest(".card"));
        });
        break;
      case "task.reordered":
        queue(column(data.stage));
        break;
      case "task.archived":
      case "task.unarchived":
        // An archived live card is closed, one brought back from live returns there.
        queue(column(data.stage));
        queue(column(data.from));
        queue(column(data.to));
        queue(column("done"));
        break;
      case "task.updated":
      case "task.tracker_unlogged":
        // A done task can leave the done column (archived) when it is marked as logged.
        queue(data.stage === "done" ? column("done") : changed(data.key, data.stage));
        break;
      case "task.session_bound":
      case "task.session_unbound":
        queue(changed(data.key, data.stage));
        break;
      case "report.added":
        queue(card(data.key) || column(data.stage));
        break;
      case "comment.added":
      case "comment.read":
        // The card's unread replies chip.
        queue(card(data.key));
        break;
      case "session.status_changed":
      case "session.seen":  // a rename: the card's session tooltip
        // One event names every bound task of this project; a card not on the board is skipped.
        (data.keys || []).forEach(function (key) { queue(card(key)); });
        break;
    }
    var kinds = /^task\.(created|stage_changed|(un)?archived|updated|tracker_unlogged|purged)$/;
    if (kinds.test(data.kind) && touchesDone(data)) {
      queue(column("archive"));
    }
  }

  function reconnect() {
    if (!live) return;
    if (source) source.close();
    // htmx re-initialises an element whose attributes changed; the SSE extension then opens a
    // new EventSource through createEventSource above.
    var u = new URL(live.getAttribute("sse-connect"), window.location.origin);
    u.searchParams.set("r", String(Date.now()));
    live.setAttribute("sse-connect", u.pathname + u.search);
    htmx.process(live);
  }

  // The clipboard API needs a secure context, which http://127.0.0.1 is; elsewhere (LAN host)
  // onFail runs, and the caller shows the text to copy by hand.
  function writeClipboard(text, onOk, onFail) {
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(onOk, onFail);
    } else {
      onFail();
    }
  }

  // "Copy link" next to "Open in desktop"; without the clipboard the link is shown selected.
  function copyLink(button) {
    var link = button.dataset.link;
    var field = button.parentNode.querySelector(".link-text");
    function fallback() {
      if (!field) return;
      field.hidden = false;
      field.focus();
      field.select();
      button.textContent = "Selected: copy it";
    }
    writeClipboard(link, function () {
      button.textContent = "Copied";
      window.setTimeout(function () { button.textContent = "Copy link"; }, 1500);
    }, fallback);
  }

  // "Copy the brief" of the state line: the same clipboard rule as Copy link; the fallback opens
  // the fold with the brief selected.
  function copyBrief(button) {
    var line = button.closest(".state-line");
    var field = line && line.querySelector(".brief-text");
    if (!field) return;
    function fallback() {
      var fold = field.closest("details");
      if (fold) fold.open = true;
      field.focus();
      field.select();
      button.textContent = "Selected: copy it";
    }
    writeClipboard(field.value, function () {
      button.textContent = "Copied";
      window.setTimeout(function () { button.textContent = "Copy the brief"; }, 1500);
    }, fallback);
  }

  // The "worktree" mark of a Code row line (_code_row.html): copies the worktree's path; without
  // the clipboard the path is shown in a prompt to copy by hand.
  function copyPath(button) {
    var path = button.dataset.path;
    writeClipboard(path, function () {
      button.textContent = "copied";
      window.setTimeout(function () { button.textContent = "worktree"; }, 1500);
    }, function () {
      window.prompt("Worktree path", path);
    });
  }

  // Open, In terminal, for an ended session: the answer (or the refusal, a 409 with its reason) is
  // shown in the state line. After a success the button stays disabled: the server refuses a
  // second Open until the session starts, and the card refreshes on `session.terminal_opened`.
  document.addEventListener("submit", function (event) {
    var form = event.target.closest && event.target.closest("form.open-terminal");
    if (!form) return;
    event.preventDefault();
    var note = form.closest(".state-line").querySelector(".state-result");
    var button = form.querySelector("button");
    button.disabled = true;
    fetch(form.action, { method: "POST", credentials: "same-origin", body: new FormData(form) })
      .then(function (response) {
        return response.text().then(function (text) { return { ok: response.ok, text: text }; });
      }, function () { return { ok: false, text: "relaybay did not answer." }; })
      .then(function (answer) {
        note.textContent = answer.ok ? "Opening… " + answer.text : answer.text;
        note.classList.toggle("is-error", !answer.ok);
        note.hidden = false;
        if (answer.ok) button.textContent = "Opening…";
        else button.disabled = false;
      });
  });

  // --- task dialog: /p/<slug>?task=<key> --------------------------------------------------
  // Opening pushes the ?task= URL; Back, Esc, the close button and a click on the backdrop close
  // it. The board under it keeps updating; the dialog refetches its read-only part on events for
  // its task, and its form only while the user has not typed into it.

  var dialog = null;
  var pushed = false;     // the open dialog added a history entry that closing must undo
  var fromHistory = false;

  function projectPath() { return "/p/" + encodeURIComponent(live.dataset.project); }

  // The board URL with the open task; search and archive filters in the URL are kept.
  function boardUrl(key, tab) {
    var params = new URLSearchParams(window.location.search);
    params.delete("task");
    params.delete("tab");
    if (key) params.set("task", key);
    if (key && (tab === "review" || tab === "plan")) params.set("tab", tab);
    var query = params.toString();
    return projectPath() + (query ? "?" + query : "");
  }

  // The dialog's edit form only: a form there that shares the .task-form layout class but
  // sits in no .task-form-box is no edit form.
  var EDIT_FORM = ".task-form-box > form.task-form";
  function editForm() { return dialog.querySelector(EDIT_FORM); }

  function openTask(key, push, tab) {
    if (dialog.dataset.key !== key) {
      dialog.dataset.key = key;
      dialog.replaceChildren(loadingNote("Loading " + key + "…"));
      htmx.ajax("GET", projectPath() + "/t/" + encodeURIComponent(key) + "/dialog" +
        (tab === "review" || tab === "plan" ? "?tab=" + tab : ""),
        { target: dialog, swap: "innerHTML" });
    } else {
      showTab(dialog, tab === "review" || tab === "plan" ? tab : "overview");
    }
    if (!dialog.open) dialog.showModal();
    if (!push) return;
    // The URL still names a task when this open raced the previous close: reuse that entry.
    if (new URLSearchParams(window.location.search).has("task")) {
      window.history.replaceState({ task: key }, "", boardUrl(key, tab));
    } else {
      window.history.pushState({ task: key }, "", boardUrl(key, tab));
      pushed = true;
    }
  }

  // Overview | Plan | Review tabs of the task dialog; the open tab is in the URL (?tab=plan).
  function showTab(root, name) {
    var tabs = root.querySelectorAll(".dialog-tab");
    if (!tabs.length) return;
    // The dialog keeps the height it has reached: a short tab (an empty plan) does not shrink it.
    var shown = root.querySelector('.dialog-body[role="tabpanel"]:not([hidden])');
    var frame = root.querySelector(".dialog-frame") || root;  // replaced with every task
    if (shown) {
      var keep = Math.max(shown.offsetHeight, parseFloat(frame.dataset.panelHeight || "0"));
      frame.dataset.panelHeight = String(keep);
      root.querySelectorAll('.dialog-body[role="tabpanel"]').forEach(function (panel) {
        panel.style.minHeight = keep + "px";
      });
    }
    tabs.forEach(function (tab) {
      var on = tab.dataset.tab === name;
      tab.setAttribute("aria-selected", on ? "true" : "false");
      var panel = document.getElementById(tab.getAttribute("aria-controls"));
      if (panel) panel.hidden = !on;
    });
  }

  function loadingNote(text) {
    var p = document.createElement("p");
    p.className = "dialog-loading muted";
    p.textContent = text;
    return p;
  }

  function commentDraft(root) {
    var field = root.querySelector("form.comment-form textarea");
    return !!(field && field.value.trim());
  }

  function refreshDialog() {
    if (answerDraft(dialog)) {
      heldForAnswer.set("dialog", function () { if (dialog && dialog.open) refreshDialog(); });
      return;
    }
    queue(dialog.querySelector(".task-view"));  // the comment thread is inside it
    queue(dialog.querySelector(".dialog-area"));
    queueReview(dialog.dataset.key);
    var form = editForm();
    if (!form) return;
    if (form.dataset.dirty) {
      var note = form.querySelector(".form-stale");
      if (note) note.hidden = false;
    } else {
      var box = form.closest(".task-form-box");
      if (box) refreshForm(box);
    }
  }

  // The save's own events arrive right after it: a refetch would wipe its rule warnings at once.
  // While they are shown (5 s), a refresh is deferred to the end of that time, not dropped.
  var WARNING_HOLD_MS = 5000;
  function refreshForm(box) {
    if (!box.querySelector(".form-warning")) { queue(box); return; }
    if (!box.dataset.warnedAt) box.dataset.warnedAt = String(Date.now());
    var left = WARNING_HOLD_MS - (Date.now() - Number(box.dataset.warnedAt));
    if (left <= 0) { queue(box); return; }
    if (box.dataset.refreshDeferred) return;
    box.dataset.refreshDeferred = "1";
    window.setTimeout(function () {
      var form = box.querySelector(EDIT_FORM);
      if (!document.body.contains(box) || !form) return;
      if (form.dataset.dirty) {
        var note = form.querySelector(".form-stale");
        if (note) note.hidden = false;
      } else {
        queue(box);
      }
    }, left);
  }

  // Every way of closing the dialog asks before throwing away unsaved edits.
  function mayDiscard() {
    var form = editForm();
    return !(form && form.dataset.dirty) || window.confirm("Discard your edits?");
  }

  function requestClose() {
    if (mayDiscard()) dialog.close();
  }

  function setupDialog() {
    dialog = document.getElementById("task-dialog");
    if (!dialog) return;

    dialog.addEventListener("close", function () {
      // "close" is dispatched asynchronously: a task opened in the meantime stays open.
      if (dialog.open) return;
      delete dialog.dataset.key;
      dialog.replaceChildren();
      if (fromHistory) {
        fromHistory = false;
      } else if (pushed) {
        // Also async: a task opened before this back() lands is closed by its popstate (rare race).
        window.history.back();
      } else if (new URLSearchParams(window.location.search).has("task")) {
        window.history.replaceState(null, "", boardUrl(null));
      }
      pushed = false;
    });
    // Handle Esc ourselves: Chromium makes a repeated Esc "cancel" non-cancelable, which would
    // close the dialog even after the user chose to keep their edits.
    dialog.addEventListener("keydown", function (event) {
      if (event.key !== "Escape") return;
      event.preventDefault();
      requestClose();
    });
    dialog.addEventListener("cancel", function (event) {
      if (!mayDiscard()) event.preventDefault();
    });
    dialog.addEventListener("click", function (event) {
      // A click on the backdrop targets the dialog itself, outside its box.
      if (event.target !== dialog) return;
      var r = dialog.getBoundingClientRect();
      var inside = event.clientX >= r.left && event.clientX <= r.right &&
        event.clientY >= r.top && event.clientY <= r.bottom;
      if (!inside) requestClose();
    });
    dialog.addEventListener("htmx:responseError", function (event) {
      if (event.detail.target !== dialog) return;
      dialog.replaceChildren(loadingNote("Could not load the task (HTTP " +
        event.detail.xhr.status + "). Close this and reload the board."));
    });
    dialog.addEventListener("input", function (event) {
      var form = event.target.closest(EDIT_FORM);
      if (form) form.dataset.dirty = "1";
    });

    window.addEventListener("popstate", function () {
      var params = new URLSearchParams(window.location.search);
      var key = params.get("task");
      if (key) {
        openTask(key, false, params.get("tab"));
      } else if (dialog.open) {
        if (!mayDiscard()) {
          // Back already left the ?task= entry: put it back so URL and dialog agree.
          window.history.pushState({ task: dialog.dataset.key }, "", boardUrl(dialog.dataset.key));
          pushed = true;
          return;
        }
        fromHistory = true;
        dialog.close();
      }
    });

    if (dialog.dataset.open) {
      dialog.dataset.key = dialog.dataset.open;
      delete dialog.dataset.open;
      dialog.showModal();
    }
  }

  // --- what the fragments do not hold: a refresh renders every card collapsed and every older
  // report closed, so their state lives here and is put back after each swap. Storage can be
  // unavailable: the choice then lasts until the page is left.

  var COMPACT_KEY = "relaybay.compact";  // read by nav.js before the first paint
  var EXPANDED_KEY = "relaybay.compact.expanded";
  var EXPANDED_MAX = 200;
  var OPEN_REPORTS_KEY = "relaybay.reports.open";
  var FOLDS_KEY = "relaybay.folds";  // section key -> open, for all tasks

  function storedSet(area, key) {
    try {
      return new Set(JSON.parse(window[area].getItem(key) || "[]"));
    } catch (e) {
      return new Set();
    }
  }
  function storeValue(area, key, value) {
    try { window[area].setItem(key, value); } catch (e) { /* see above */ }
  }
  var expandedCards = storedSet("localStorage", EXPANDED_KEY);
  // sessionStorage: the task page reloads itself on most live events.
  var openReports = storedSet("sessionStorage", OPEN_REPORTS_KEY);

  function storedFolds() {
    try {
      return JSON.parse(window.localStorage.getItem(FOLDS_KEY) || "{}") || {};
    } catch (e) {
      return {};
    }
  }
  var folds = storedFolds();
  function applyFolds(root) {
    root.querySelectorAll("details[data-fold]").forEach(function (details) {
      var open = folds[details.dataset.fold];
      if (open !== undefined) details.open = open;
    });
  }

  function showCardExpanded(button, on) {
    var card = button.closest(".card");
    var text = (on ? "Collapse " : "Expand ") + card.dataset.key;
    card.classList.toggle("is-expanded", on);
    button.setAttribute("aria-expanded", on ? "true" : "false");
    button.setAttribute("aria-label", text);
    button.title = text;
  }
  function restoreKept(root) {
    applyFolds(root);
    root.querySelectorAll(".card-expand").forEach(function (button) {
      showCardExpanded(button, expandedCards.has(button.closest(".card").dataset.key));
    });
    root.querySelectorAll("details[data-report]").forEach(function (details) {
      if (openReports.has(details.dataset.report)) details.open = true;
    });
  }
  function toggleCard(button) {
    var key = button.closest(".card").dataset.key;
    var on = !expandedCards.has(key);
    if (on) expandedCards.add(key); else expandedCards.delete(key);
    showCardExpanded(button, on);
    var kept = Array.from(expandedCards).slice(-EXPANDED_MAX);
    expandedCards = new Set(kept);
    storeValue("localStorage", EXPANDED_KEY, JSON.stringify(kept));
  }
  function showCompactButton() {
    var button = document.querySelector(".board-compact");
    if (!button) return;
    button.setAttribute("aria-pressed", document.documentElement.dataset.compact ? "true" : "false");
  }
  function toggleCompact() {
    var root = document.documentElement;
    if (root.dataset.compact) delete root.dataset.compact; else root.dataset.compact = "1";
    storeValue("localStorage", COMPACT_KEY, root.dataset.compact ? "1" : "0");
    showCompactButton();
  }

  document.addEventListener("htmx:load", function (event) {
    if (event.detail.elt.querySelectorAll) restoreKept(event.detail.elt);
  });
  // Right after the swap, ahead of htmx:load (which waits for the settle): no flash of an open
  // section the owner closed.
  document.addEventListener("htmx:afterSwap", function () { applyFolds(document); });
  // The click, not "toggle": toggle also fires for a section just rendered open, and would take
  // that for the owner's choice. Enter and Space on a summary arrive as a click too.
  document.addEventListener("click", function (event) {
    var summary = event.target.closest && event.target.closest("summary");
    var details = summary && summary.parentElement;
    if (!details || !details.matches("details[data-fold]")) return;
    folds[details.dataset.fold] = !details.open;
    storeValue("localStorage", FOLDS_KEY, JSON.stringify(folds));
  });
  // "toggle" does not bubble, hence the capture.
  document.addEventListener("toggle", function (event) {
    var details = event.target;
    if (!details.matches || !details.matches("details[data-report]")) return;
    if (details.open) openReports.add(details.dataset.report);
    else openReports.delete(details.dataset.report);
    storeValue("sessionStorage", OPEN_REPORTS_KEY, JSON.stringify(Array.from(openReports)));
  }, true);

  document.addEventListener("click", function (event) {
    if (!event.target.closest) return;
    var chevron = event.target.closest(".card-expand");
    if (chevron) {
      toggleCard(chevron);
      return;
    }
    if (event.target.closest(".board-compact")) {
      toggleCompact();
      return;
    }
    var button = event.target.closest(".copy-link");
    if (button) {
      event.preventDefault();
      copyLink(button);
      return;
    }
    var brief = event.target.closest(".copy-brief");
    if (brief) {
      event.preventDefault();
      copyBrief(brief);
      return;
    }
    var mark = event.target.closest(".copy-path");
    if (mark) {
      event.preventDefault();
      copyPath(mark);
      return;
    }
    var plain = event.button === 0 &&
      !(event.ctrlKey || event.metaKey || event.shiftKey || event.altKey);
    var open = event.target.closest(
      "a.card-open[data-task], a.review-chip[data-task], a.plan-chip[data-task]");
    if (open && dialog && plain) {
      event.preventDefault();
      openTask(open.dataset.task, true, open.dataset.tab);
      return;
    }
    var tab = event.target.closest(".dialog-tab");
    if (tab && dialog && dialog.contains(tab)) {
      showTab(dialog, tab.dataset.tab);
      if (dialog.dataset.key) {
        window.history.replaceState(window.history.state, "",
          boardUrl(dialog.dataset.key, tab.dataset.tab));
      }
      return;
    }
    var shot = event.target.closest("a[data-viewer]");
    if (shot && plain) {
      event.preventDefault();
      openViewer(shot);
      return;
    }
    var pager = event.target.closest(".pager-link[data-page]");
    if (pager && plain) {
      event.preventDefault();
      setPage(parseInt(pager.dataset.page, 10));
      return;
    }
    if (event.target.closest("[data-notify-enable]")) {
      askNotifications();
      return;
    }
    if (dialog && event.target.closest(".dialog-close")) {
      requestClose();
      return;
    }
    var reload = event.target.closest(".form-reload");
    if (reload) queue(reload.closest(".task-form-box"));
  });

  // The Review tab's "accepted / all" and the Plan tab's "done / all" follow their panels.
  document.addEventListener("htmx:load", function (event) {
    var panel = event.detail.elt;
    if (!panel.matches || !dialog) return;
    var name = panel.matches(".review[data-count]") ? "review" :
      panel.matches(".plan[data-count]") ? "plan" : null;
    if (!name) return;
    var count = dialog.querySelector(".dialog-tab[data-tab=" + name + "] .col-count");
    if (count) count.textContent = panel.dataset.count;
  });

  // A sent comment clears its form; a refused one (error shown in the thread) keeps the text.
  document.addEventListener("htmx:afterRequest", function (event) {
    var form = event.target;
    var xhr = event.detail.xhr;
    var saved = event.detail.successful && xhr && xhr.getResponseHeader("X-Relaybay-Comment") === "saved";
    if (form.matches && form.matches("form.tab-empty-ask")) {
      var ask = form.querySelector("button");
      var note = form.querySelector(".muted");
      if (saved) {
        if (ask) ask.disabled = true;
        if (note) note.textContent = "sent: the comment is on Overview";
      } else if (note) {
        note.textContent = "not sent: see the comments on Overview";
      }
      return;
    }
    if (!form.matches || !form.matches("form.comment-form")) return;
    if (saved) {
      form.reset();
    }
  });

  // Plain forms with `data-confirm` (deleting an environment or an access entry) ask first.
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (form.dataset && form.dataset.confirm && !window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  });

  // "Show archived" applies at once; the search applies on Enter or the Filter button.
  document.addEventListener("change", function (event) {
    // Area boxes wait for the Filter button, so several can be ticked in one go.
    if (event.target.matches && event.target.matches(".board-tools input[type=checkbox]:not([name=area])")) {
      event.target.form.requestSubmit();
    }
  });

  function refreshAges() {
    document.querySelectorAll("time[data-age]").forEach(function (el) {
      var then = Date.parse(el.getAttribute("datetime"));
      if (isNaN(then)) return;
      var s = Math.max(0, Math.floor((Date.now() - then) / 1000));
      var text = "just now";
      if (s >= 86400) text = Math.floor(s / 86400) + "d ago";
      else if (s >= 3600) text = Math.floor(s / 3600) + "h ago";
      else if (s >= 60) text = Math.floor(s / 60) + "m ago";
      el.textContent = text;
    });
  }

  // --- paged board: page 1 plan…test, page 2 live and done; ←/→ and the pager links --------
  // The page is in the URL (?page=2); the columns stay in the page, so live updates go on.

  function boardEl() { return document.getElementById("board"); }
  function pageCount() { return document.querySelectorAll(".pager-link[data-page]").length; }

  function setPage(n) {
    var board = boardEl();
    var count = pageCount();
    if (!board || !count || isNaN(n) || n < 1 || n > count) return;
    board.dataset.page = String(n);
    document.querySelectorAll(".pager-link[data-page]").forEach(function (link) {
      var on = link.dataset.page === String(n);
      link.classList.toggle("is-active", on);
      if (on) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
    });
    var params = new URLSearchParams(window.location.search);
    if (n > 1) params.set("page", String(n)); else params.delete("page");
    var query = params.toString();
    window.history.replaceState(window.history.state, "",
      window.location.pathname + (query ? "?" + query : ""));
  }

  // Keys that type or move a caret, and open dialogs (task, viewer), keep their arrows.
  function arrowsBelongElsewhere(event) {
    if (event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return true;
    var el = event.target;
    if (el && el.closest && el.closest("input, textarea, select, [contenteditable], dialog")) {
      return true;
    }
    return !!document.querySelector("dialog[open]");
  }

  document.addEventListener("keydown", function (event) {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    var board = boardEl();
    if (!board || !pageCount() || arrowsBelongElsewhere(event)) return;
    var current = parseInt(board.dataset.page || "1", 10);
    var next = current + (event.key === "ArrowRight" ? 1 : -1);
    if (next < 1 || next > pageCount()) return;
    event.preventDefault();
    setPage(next);
  });

  // --- screenshot viewer: full screen, fit, caption, ←/→, Esc, counter, swipe ---------------

  var viewer = null;
  var shots = [];
  var shotIndex = 0;

  function showShot(i) {
    if (!shots.length || window.relaybayAnnotate.holds()) return;
    shotIndex = (i + shots.length) % shots.length;
    var link = shots[shotIndex];
    var img = viewer.querySelector(".viewer-img");
    img.src = link.getAttribute("href");
    var inner = link.querySelector("img");
    img.alt = inner ? inner.alt : "";
    viewer.querySelector(".viewer-caption").textContent = link.dataset.caption || "";
    viewer.querySelector(".viewer-count").textContent = (shotIndex + 1) + " / " + shots.length;
    var many = shots.length > 1;
    viewer.querySelector(".viewer-prev").hidden = !many;
    viewer.querySelector(".viewer-next").hidden = !many;
    window.relaybayAnnotate.show(link);
  }

  function openViewer(link) {
    if (!viewer) return;
    var scope = link.closest(".review") || document;
    shots = Array.prototype.slice.call(scope.querySelectorAll("a[data-viewer]"));
    showShot(Math.max(0, shots.indexOf(link)));
    if (!viewer.open) viewer.showModal();
  }

  // Also from the `close` event, for a close the page did not ask for. That event is queued, and
  // a browser may hold it back while the window is hidden, so the page does not wait for it.
  function afterViewerClosed() {
    if (viewer.open) return;
    viewer.querySelector(".viewer-img").removeAttribute("src");
    window.relaybayAnnotate.hide();
    if (!staleBehindViewer) return;
    staleBehindViewer = false;
    if (commentDraft(document)) {
      queue(document.querySelector(".task-view"));
      queue(thread(live.dataset.task));
    } else {
      window.location.reload();
    }
  }

  function closeViewer() {
    if (window.relaybayAnnotate.holds()) return;
    viewer.close();
    afterViewerClosed();
  }

  function setupViewer() {
    viewer = document.getElementById("viewer");
    if (!viewer) return;
    window.relaybayAnnotate.setup(viewer);
    viewer.addEventListener("keydown", function (event) {
      if (window.relaybayAnnotate.onKey(event)) return;
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        event.stopPropagation();
        showShot(shotIndex + (event.key === "ArrowRight" ? 1 : -1));
      } else if (event.key === "Escape") {
        // Only the viewer closes: the task dialog under it stays open.
        event.preventDefault();
        event.stopPropagation();
        closeViewer();
      }
    });
    viewer.addEventListener("click", function (event) {
      if (event.target.closest(".viewer-prev")) showShot(shotIndex - 1);
      else if (event.target.closest(".viewer-next")) showShot(shotIndex + 1);
      else if (event.target.closest(".viewer-close") || event.target === viewer) closeViewer();
    });
    var startX = null;
    viewer.addEventListener("touchstart", function (event) {
      var swipes = event.touches.length === 1 && !window.relaybayAnnotate.takesTouch();
      startX = swipes ? event.touches[0].clientX : null;
    }, { passive: true });
    viewer.addEventListener("touchend", function (event) {
      if (startX === null || !event.changedTouches.length) return;
      var dx = event.changedTouches[0].clientX - startX;
      startX = null;
      if (Math.abs(dx) > 40) showShot(shotIndex + (dx < 0 ? 1 : -1));
    });
    // A close the page did not ask for (the browser's own cancel) waits like the rest.
    viewer.addEventListener("cancel", function (event) {
      if (window.relaybayAnnotate.holds()) event.preventDefault();
    });
    viewer.addEventListener("close", function () {
      afterViewerClosed();
    });
  }

  // --- paste a screenshot into a review step (Ctrl+V) ---------------------------------------

  function csrfValue() {
    var field = document.querySelector("input[name=csrf_token]");
    return field ? field.value : "";
  }

  document.addEventListener("paste", function (event) {
    var step = event.target.closest && event.target.closest(".review-step[data-paste]");
    if (!step || !event.clipboardData) return;
    var file = null;
    Array.prototype.forEach.call(event.clipboardData.items || [], function (item) {
      if (!file && item.kind === "file" && item.type.indexOf("image/") === 0) {
        file = item.getAsFile();
      }
    });
    if (!file) return; // plain text goes into the comment box as usual
    event.preventDefault();
    var note = step.querySelector(".paste-note");
    if (note) note.textContent = "Uploading the screenshot…";
    fetch(step.dataset.paste, {
      method: "POST",
      credentials: "same-origin",
      headers: { "X-Relaybay-CSRF": csrfValue(), "Content-Type": file.type },
      body: file
    }).then(function (response) {
      return response.text().then(function (text) {
        if (!response.ok) throw new Error(text || "HTTP " + response.status);
        var panel = step.closest(".review");
        if (panel) htmx.trigger(panel, "rb:refresh");
      });
    }).catch(function (error) {
      if (note) note.textContent = "Not attached: " + error.message;
    });
  });

  // --- browser notification: "Waiting for your acceptance: <task>" ----------------------------
  // Permission is asked only from the button in Settings → Notifications.

  function notifyAcceptance(data) {
    if (data.to !== "review" && data.to !== "test") return;
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    var title = "Waiting for your acceptance: " + (data.title || data.key);
    try {
      var note = new Notification(title, { body: data.key + " · " + data.to, tag: data.key });
      note.onclick = function () {
        window.focus();
        window.location.href = "/p/" + encodeURIComponent(data.project) + "?task=" +
          encodeURIComponent(data.key) + "&tab=review";
      };
    } catch (e) {
      // Some browsers allow notifications only from a service worker; then none is shown.
    }
  }

  function showNotifyState() {
    var state = document.querySelector("[data-notify-state]");
    var button = document.querySelector("[data-notify-enable]");
    if (!state) return;
    if (!("Notification" in window)) {
      state.textContent = "This browser does not support notifications.";
      return;
    }
    var texts = {
      granted: "Allowed: this browser shows them while a relaybay tab is open.",
      denied: "Blocked in this browser; allow them in its site settings.",
      "default": "Not allowed yet."
    };
    state.textContent = texts[Notification.permission] || "";
    if (button) button.hidden = Notification.permission !== "default";
  }

  function askNotifications() {
    if (!("Notification" in window)) return;
    Notification.requestPermission().then(showNotifyState);
  }

  // A deferred script runs after parsing but before htmx processes the page on DOMContentLoaded,
  // so the starting id must be read here, not in a DOMContentLoaded handler.
  htmx.createEventSource = createEventSource;
  live = document.getElementById("live");
  if (!live) { setStatus("off"); return; }
  lastId = parseInt(live.dataset.lastEventId || "0", 10) || 0;
  setupDialog();
  setupViewer();
  showNotifyState();
  showCompactButton();
  restoreKept(document);
  document.addEventListener("visibilitychange", function () {
    if (document.visibilityState === "visible") reconnect();
  });
  window.addEventListener("online", reconnect);
  window.setInterval(refreshAges, 60000);
})();

// The session picker in the task dialog and the board's area filter close on a click outside
// them or on Escape.
const OPEN_PICKERS = ".bind-picker[open], .area-filter[open], .filters-panel[open]";
document.addEventListener("click", (event) => {
  for (const picker of document.querySelectorAll(OPEN_PICKERS)) {
    if (!picker.contains(event.target)) picker.removeAttribute("open");
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  for (const picker of document.querySelectorAll(OPEN_PICKERS)) picker.removeAttribute("open");
});

// Areas as a tag input (names compare without regard to case, as the server does).
// The task form: chips with a cross for the chosen areas, a text box that adds a name on Enter or
// a comma, and the project's other areas as chips that add themselves; the hidden `area` field
// carries the names (plus a name still being typed). The board's area filter: a cross on a chosen
// area drops it from the filter and applies the filter at once.
(() => {
  const key = (name) => name.trim().replace(/\s+/g, " ").toLowerCase();
  const tags = (box) => [...box.querySelectorAll(".area-tags .area-tag")].map((t) => t.dataset.area);
  const colorOf = (box, name) => {
    const pick = [...box.querySelectorAll(".area-pick[data-area]")].find((p) => key(p.dataset.area) === key(name));
    return (pick && pick.dataset.color) || "slate";
  };
  const store = (box) => {
    const hidden = box.querySelector("input[name=area]");
    const typed = box.querySelector(".area-new");
    if (!hidden) return;
    const pending = typed ? typed.value.split(",").map((n) => n.trim()).filter(Boolean) : [];
    hidden.value = [...tags(box), ...pending].join(", ");
    const chosen = new Set(tags(box).map(key));
    for (const pick of box.querySelectorAll(".area-pick[data-area]")) {
      const on = chosen.has(key(pick.dataset.area));
      pick.hidden = on;
      pick.setAttribute("aria-pressed", on ? "true" : "false");
    }
    // An input event marks the form as edited, so live refreshes keep the user's choice.
    hidden.dispatchEvent(new Event("input", { bubbles: true }));
  };
  const add = (box, name) => {
    const clean = name.trim().replace(/\s+/g, " ");
    if (!clean || tags(box).some((n) => key(n) === key(clean))) return;
    const chip = document.createElement("span");
    chip.className = `area-chip area-${colorOf(box, clean)} area-tag`;
    chip.dataset.area = clean;
    chip.textContent = clean;
    const x = document.createElement("button");
    x.type = "button";
    x.className = "area-x";
    x.setAttribute("aria-label", `Remove ${clean}`);
    x.textContent = "×";
    chip.append(x);
    box.querySelector(".area-tags").insertBefore(chip, box.querySelector(".area-new"));
  };
  const commit = (box) => {
    const typed = box.querySelector(".area-new");
    if (!typed || !typed.value.trim()) return;
    for (const name of typed.value.split(",")) add(box, name);
    typed.value = "";
    store(box);
  };
  document.addEventListener("click", (event) => {
    const target = event.target.closest ? event.target : null;
    if (!target) return;
    const filterX = target.closest("[data-drop-area]");
    if (filterX) {
      event.preventDefault(); // not a toggle of a dropdown
      const wanted = key(filterX.dataset.dropArea);
      const form = filterX.closest("form");
      if (!form) return;
      for (const box of form.querySelectorAll("input[type=checkbox][name=area]")) {
        if (key(box.value) === wanted) box.checked = false;
      }
      form.requestSubmit ? form.requestSubmit() : form.submit();
      return;
    }
    const box = target.closest(".area-field");
    if (!box) return;
    const x = target.closest(".area-x");
    if (x) {
      x.closest(".area-tag").remove();
      store(box);
      box.querySelector(".area-new")?.focus();
      return;
    }
    const pick = target.closest(".area-pick[data-area]");
    if (pick) {
      add(box, pick.dataset.area);
      store(box);
      return;
    }
    if (target.closest(".area-tags")) box.querySelector(".area-new")?.focus();
  });
  document.addEventListener("keydown", (event) => {
    if (!event.target.closest) return;
    const filterX = event.target.closest("[data-drop-area]");
    if (filterX && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      filterX.click();
      return;
    }
    const typed = event.target.closest(".area-new");
    if (!typed) return;
    const box = typed.closest(".area-field");
    if (event.key === "Enter" || event.key === ",") {
      event.preventDefault(); // Enter would submit the task form
      commit(box);
    } else if (event.key === "Backspace" && !typed.value) {
      const last = box.querySelector(".area-tags .area-tag:last-of-type");
      if (last) {
        last.remove();
        store(box);
      }
    }
  });
  document.addEventListener("input", (event) => {
    const typed = event.target.closest && event.target.closest(".area-new");
    if (!typed) return;
    // A comma typed or pasted ends a name, also where no keydown came first.
    if (typed.value.includes(",")) commit(typed.closest(".area-field"));
    else store(typed.closest(".area-field"));
  });
  document.addEventListener("focusout", (event) => {
    const typed = event.target.closest && event.target.closest(".area-new");
    if (typed) commit(typed.closest(".area-field"));
  });
})();

// A backlog item not seen yet carries "new"; once it has been on screen it is recorded as seen
// (POST /backlog/seen) and the mark is gone from the next render.
(() => {
  if (!("IntersectionObserver" in window)) return;
  const pending = new Set();
  let timer = null;
  const csrf = () => {
    const field = document.querySelector("input[name=csrf_token]");
    return field ? field.value : "";
  };
  const send = () => {
    timer = null;
    if (!pending.size) return;
    const ids = Array.from(pending);
    pending.clear();
    fetch("/backlog/seen", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Relaybay-CSRF": csrf() },
      body: JSON.stringify({ ids }),
    }).catch(() => ids.forEach((id) => pending.add(id)));
  };
  const observer = new IntersectionObserver((entries) => {
    if (document.visibilityState !== "visible") return;
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      const id = Number(entry.target.dataset.unseen);
      if (id > 0) pending.add(id);
      observer.unobserve(entry.target);
    }
    if (pending.size && !timer) timer = window.setTimeout(send, 1000);
  }, { threshold: 1 });
  const watch = (root) => {
    (root.querySelectorAll ? root : document).querySelectorAll("[data-unseen]").forEach((el) => observer.observe(el));
  };
  watch(document);
  document.addEventListener("htmx:load", (event) => watch(event.target || document));
  window.addEventListener("pagehide", send);
})();

// Sign-in keeps the section a link pointed at: the browser carried the #anchor to /login, and a
// form posted to an action with that anchor lands back on it after the redirect.
(function () {
  "use strict";
  var form = document.querySelector("form.login-card");
  if (form && location.hash) form.setAttribute("action", "/login" + location.hash);
})();
