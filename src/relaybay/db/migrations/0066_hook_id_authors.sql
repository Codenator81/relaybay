-- Names written as `<Claude Code session id> (in <session name>)` before a hook id passed as
-- `session` stopped being taken as the caller's name: every author, actor and "by" column, and
-- the `session` and `changes.waiting_on` fields of event payloads, keep only the session's name.
-- Only a value that starts with a UUID followed by " (in " changes; a closing ")" goes (the old
-- writer cut long values to the name limit, losing it). shown_author in domain/hooks.py reads
-- the same shape for anything this does not reach.
-- (length - 41 - (ends with ")")): the characters after the 41-character prefix, minus that ")".
CREATE TEMP TABLE hook_prefix (pattern TEXT NOT NULL);
INSERT INTO hook_prefix VALUES ('[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]-[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]-[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]-[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F]-[0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F][0-9a-fA-F] (in ');

UPDATE annotation SET created_by = substr(created_by, 42, length(created_by) - 41 - (substr(created_by, -1) = ')'))
    WHERE substr(created_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(created_by) > 42;
UPDATE annotation_reply SET author = substr(author, 42, length(author) - 41 - (substr(author, -1) = ')'))
    WHERE substr(author, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(author) > 42;
UPDATE app_setting SET updated_by = substr(updated_by, 42, length(updated_by) - 41 - (substr(updated_by, -1) = ')'))
    WHERE substr(updated_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(updated_by) > 42;
UPDATE approval SET requested_by = substr(requested_by, 42, length(requested_by) - 41 - (substr(requested_by, -1) = ')'))
    WHERE substr(requested_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(requested_by) > 42;
UPDATE approval SET decided_by = substr(decided_by, 42, length(decided_by) - 41 - (substr(decided_by, -1) = ')'))
    WHERE substr(decided_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(decided_by) > 42;
UPDATE approval SET used_by = substr(used_by, 42, length(used_by) - 41 - (substr(used_by, -1) = ')'))
    WHERE substr(used_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(used_by) > 42;
UPDATE approval SET used_session = substr(used_session, 42, length(used_session) - 41 - (substr(used_session, -1) = ')'))
    WHERE substr(used_session, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(used_session) > 42;
UPDATE approval SET reserved_for = substr(reserved_for, 42, length(reserved_for) - 41 - (substr(reserved_for, -1) = ')'))
    WHERE substr(reserved_for, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(reserved_for) > 42;
UPDATE attachment SET created_by = substr(created_by, 42, length(created_by) - 41 - (substr(created_by, -1) = ')'))
    WHERE substr(created_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(created_by) > 42;
UPDATE backlog_item SET created_by = substr(created_by, 42, length(created_by) - 41 - (substr(created_by, -1) = ')'))
    WHERE substr(created_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(created_by) > 42;
UPDATE backlog_item SET decided_by = substr(decided_by, 42, length(decided_by) - 41 - (substr(decided_by, -1) = ')'))
    WHERE substr(decided_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(decided_by) > 42;
UPDATE backlog_item SET assignee = substr(assignee, 42, length(assignee) - 41 - (substr(assignee, -1) = ')'))
    WHERE substr(assignee, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(assignee) > 42;
UPDATE comment SET author = substr(author, 42, length(author) - 41 - (substr(author, -1) = ')'))
    WHERE substr(author, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(author) > 42;
UPDATE decision SET decided_by = substr(decided_by, 42, length(decided_by) - 41 - (substr(decided_by, -1) = ')'))
    WHERE substr(decided_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(decided_by) > 42;
UPDATE document SET file_changed_by = substr(file_changed_by, 42, length(file_changed_by) - 41 - (substr(file_changed_by, -1) = ')'))
    WHERE substr(file_changed_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(file_changed_by) > 42;
UPDATE document_version SET author = substr(author, 42, length(author) - 41 - (substr(author, -1) = ')'))
    WHERE substr(author, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(author) > 42;
UPDATE environment SET updated_by = substr(updated_by, 42, length(updated_by) - 41 - (substr(updated_by, -1) = ')'))
    WHERE substr(updated_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(updated_by) > 42;
UPDATE environment_access SET updated_by = substr(updated_by, 42, length(updated_by) - 41 - (substr(updated_by, -1) = ')'))
    WHERE substr(updated_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(updated_by) > 42;
UPDATE environment_proposal SET proposed_by = substr(proposed_by, 42, length(proposed_by) - 41 - (substr(proposed_by, -1) = ')'))
    WHERE substr(proposed_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(proposed_by) > 42;
UPDATE environment_proposal SET decided_by = substr(decided_by, 42, length(decided_by) - 41 - (substr(decided_by, -1) = ')'))
    WHERE substr(decided_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(decided_by) > 42;
UPDATE event SET actor = substr(actor, 42, length(actor) - 41 - (substr(actor, -1) = ')'))
    WHERE substr(actor, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(actor) > 42;
UPDATE memory SET author = substr(author, 42, length(author) - 41 - (substr(author, -1) = ')'))
    WHERE substr(author, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(author) > 42;
UPDATE memory_block SET updated_by = substr(updated_by, 42, length(updated_by) - 41 - (substr(updated_by, -1) = ')'))
    WHERE substr(updated_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(updated_by) > 42;
UPDATE plan_revision SET author = substr(author, 42, length(author) - 41 - (substr(author, -1) = ')'))
    WHERE substr(author, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(author) > 42;
UPDATE plan_step SET created_by = substr(created_by, 42, length(created_by) - 41 - (substr(created_by, -1) = ')'))
    WHERE substr(created_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(created_by) > 42;
UPDATE plan_step SET added_by = substr(added_by, 42, length(added_by) - 41 - (substr(added_by, -1) = ')'))
    WHERE substr(added_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(added_by) > 42;
UPDATE policy_layer SET updated_by = substr(updated_by, 42, length(updated_by) - 41 - (substr(updated_by, -1) = ')'))
    WHERE substr(updated_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(updated_by) > 42;
UPDATE policy_proposal SET proposed_by = substr(proposed_by, 42, length(proposed_by) - 41 - (substr(proposed_by, -1) = ')'))
    WHERE substr(proposed_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(proposed_by) > 42;
UPDATE policy_proposal SET decided_by = substr(decided_by, 42, length(decided_by) - 41 - (substr(decided_by, -1) = ')'))
    WHERE substr(decided_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(decided_by) > 42;
UPDATE project SET pulse_by = substr(pulse_by, 42, length(pulse_by) - 41 - (substr(pulse_by, -1) = ')'))
    WHERE substr(pulse_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(pulse_by) > 42;
UPDATE question SET asked_by = substr(asked_by, 42, length(asked_by) - 41 - (substr(asked_by, -1) = ')'))
    WHERE substr(asked_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(asked_by) > 42;
UPDATE question SET withdrawn_by = substr(withdrawn_by, 42, length(withdrawn_by) - 41 - (substr(withdrawn_by, -1) = ')'))
    WHERE substr(withdrawn_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(withdrawn_by) > 42;
UPDATE report SET author = substr(author, 42, length(author) - 41 - (substr(author, -1) = ')'))
    WHERE substr(author, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(author) > 42;
UPDATE report_item SET dismissed_by = substr(dismissed_by, 42, length(dismissed_by) - 41 - (substr(dismissed_by, -1) = ')'))
    WHERE substr(dismissed_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(dismissed_by) > 42;
UPDATE review_step SET created_by = substr(created_by, 42, length(created_by) - 41 - (substr(created_by, -1) = ')'))
    WHERE substr(created_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(created_by) > 42;
UPDATE review_step SET decided_by = substr(decided_by, 42, length(decided_by) - 41 - (substr(decided_by, -1) = ')'))
    WHERE substr(decided_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(decided_by) > 42;
UPDATE rule_proposal SET proposed_by = substr(proposed_by, 42, length(proposed_by) - 41 - (substr(proposed_by, -1) = ')'))
    WHERE substr(proposed_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(proposed_by) > 42;
UPDATE rule_proposal SET decided_by = substr(decided_by, 42, length(decided_by) - 41 - (substr(decided_by, -1) = ')'))
    WHERE substr(decided_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(decided_by) > 42;
UPDATE rule_version SET author = substr(author, 42, length(author) - 41 - (substr(author, -1) = ')'))
    WHERE substr(author, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(author) > 42;
UPDATE saved_filter SET waiting_on = substr(waiting_on, 42, length(waiting_on) - 41 - (substr(waiting_on, -1) = ')'))
    WHERE substr(waiting_on, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(waiting_on) > 42;
UPDATE saved_filter SET session = substr(session, 42, length(session) - 41 - (substr(session, -1) = ')'))
    WHERE substr(session, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(session) > 42;
UPDATE session SET no_live_by = substr(no_live_by, 42, length(no_live_by) - 41 - (substr(no_live_by, -1) = ')'))
    WHERE substr(no_live_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(no_live_by) > 42;
UPDATE task SET waiting_on = substr(waiting_on, 42, length(waiting_on) - 41 - (substr(waiting_on, -1) = ')'))
    WHERE substr(waiting_on, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(waiting_on) > 42;
UPDATE task SET plan_accepted_by = substr(plan_accepted_by, 42, length(plan_accepted_by) - 41 - (substr(plan_accepted_by, -1) = ')'))
    WHERE substr(plan_accepted_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(plan_accepted_by) > 42;
UPDATE task SET archived_by = substr(archived_by, 42, length(archived_by) - 41 - (substr(archived_by, -1) = ')'))
    WHERE substr(archived_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(archived_by) > 42;
UPDATE task_block SET created_by = substr(created_by, 42, length(created_by) - 41 - (substr(created_by, -1) = ')'))
    WHERE substr(created_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(created_by) > 42;
UPDATE task_doc_section SET created_by = substr(created_by, 42, length(created_by) - 41 - (substr(created_by, -1) = ')'))
    WHERE substr(created_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(created_by) > 42;
UPDATE task_pr SET added_by = substr(added_by, 42, length(added_by) - 41 - (substr(added_by, -1) = ')'))
    WHERE substr(added_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(added_by) > 42;
UPDATE task_repo SET added_by = substr(added_by, 42, length(added_by) - 41 - (substr(added_by, -1) = ')'))
    WHERE substr(added_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(added_by) > 42;
UPDATE task_session SET bound_by = substr(bound_by, 42, length(bound_by) - 41 - (substr(bound_by, -1) = ')'))
    WHERE substr(bound_by, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(bound_by) > 42;
UPDATE time_mark SET actor = substr(actor, 42, length(actor) - 41 - (substr(actor, -1) = ')'))
    WHERE substr(actor, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(actor) > 42;
UPDATE tracker_worklog SET actor = substr(actor, 42, length(actor) - 41 - (substr(actor, -1) = ')'))
    WHERE substr(actor, 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(actor) > 42;
UPDATE event SET payload = json_set(payload, '$.session', substr(json_extract(payload, '$.session'), 42, length(json_extract(payload, '$.session')) - 41 - (substr(json_extract(payload, '$.session'), -1) = ')')))
    WHERE json_valid(payload) AND json_type(payload, '$.session') = 'text'
    AND substr(json_extract(payload, '$.session'), 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(json_extract(payload, '$.session')) > 42;
UPDATE event SET payload = json_set(payload, '$.changes.waiting_on', substr(json_extract(payload, '$.changes.waiting_on'), 42, length(json_extract(payload, '$.changes.waiting_on')) - 41 - (substr(json_extract(payload, '$.changes.waiting_on'), -1) = ')')))
    WHERE json_valid(payload) AND json_type(payload, '$.changes.waiting_on') = 'text'
    AND substr(json_extract(payload, '$.changes.waiting_on'), 1, 41) GLOB (SELECT pattern FROM hook_prefix) AND length(json_extract(payload, '$.changes.waiting_on')) > 42;
DROP TABLE hook_prefix;
