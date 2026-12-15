<?php
// This file is part of Moodle - http://moodle.org/
//
// Moodle is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// Moodle is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with Moodle.  If not, see <https://www.gnu.org/licenses/>.

/**
 * Upgrade steps for local_aitutor.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Upgrade the local AI Tutor plugin.
 *
 * @param int $oldversion Installed plugin version.
 * @return bool Whether the upgrade succeeded.
 */
function xmldb_local_aitutor_upgrade($oldversion): bool {
    global $DB;
    $dbman = $DB->get_manager();

    if ($oldversion < 2026120902) {
        $table = new xmldb_table('local_aitutor_lesson_map');
        $field = new xmldb_field('chapterid', XMLDB_TYPE_INTEGER, '10', null, null, null, null, 'title');
        if (!$dbman->field_exists($table, $field)) {
            $dbman->add_field($table, $field);
        }
        upgrade_plugin_savepoint(true, 2026120902, 'local', 'aitutor');
    }

    if ($oldversion < 2026121302) {
        // The importer creates new question versions on demand using Moodle's existing schema.
        upgrade_plugin_savepoint(true, 2026121302, 'local', 'aitutor');
    }

    if ($oldversion < 2026121400) {
        $table = new xmldb_table('local_aitutor_question_src');
        $table->add_field('id', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, XMLDB_SEQUENCE);
        $table->add_field('questionid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('sourcehash', XMLDB_TYPE_CHAR, '64', null, XMLDB_NOTNULL);
        $table->add_key('primary', XMLDB_KEY_PRIMARY, ['id']);
        $table->add_key('questionid', XMLDB_KEY_FOREIGN_UNIQUE, ['questionid'], 'question', ['id']);
        if (!$dbman->table_exists($table)) {
            $dbman->create_table($table);
        }
        upgrade_plugin_savepoint(true, 2026121400, 'local', 'aitutor');
    }

    if ($oldversion < 2026121500) {
        $table = new xmldb_table('local_aitutor_escalation');
        $table->add_field('id', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, XMLDB_SEQUENCE);
        $table->add_field('courseid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('userid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('cmid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, null, '0');
        $table->add_field('reason', XMLDB_TYPE_CHAR, '32', null, XMLDB_NOTNULL);
        $table->add_field('urgency', XMLDB_TYPE_CHAR, '6', null, XMLDB_NOTNULL);
        $table->add_field('summary', XMLDB_TYPE_TEXT, null, null, XMLDB_NOTNULL);
        $table->add_field('excerpt', XMLDB_TYPE_TEXT, null, null, XMLDB_NOTNULL);
        $table->add_field('status', XMLDB_TYPE_CHAR, '16', null, XMLDB_NOTNULL, null, 'open');
        $table->add_field('timecreated', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('timemodified', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('requestid', XMLDB_TYPE_CHAR, '32', null, XMLDB_NOTNULL);
        $table->add_field('noticeversion', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, null, '1');
        $table->add_field('notified', XMLDB_TYPE_INTEGER, '1', null, XMLDB_NOTNULL, null, '0');
        $table->add_key('primary', XMLDB_KEY_PRIMARY, ['id']);
        $table->add_key('courseid', XMLDB_KEY_FOREIGN, ['courseid'], 'course', ['id']);
        $table->add_key('userid', XMLDB_KEY_FOREIGN, ['userid'], 'user', ['id']);
        $table->add_index('recent', XMLDB_INDEX_NOTUNIQUE, ['courseid', 'userid', 'reason', 'timemodified']);
        if (!$dbman->table_exists($table)) {
            $dbman->create_table($table);
        }
        upgrade_plugin_savepoint(true, 2026121500, 'local', 'aitutor');
    }

    if ($oldversion < 2026121501) {
        $table = new xmldb_table('local_aitutor_escalation_event');
        $table->add_field('id', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, XMLDB_SEQUENCE);
        $table->add_field('escalationid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('timecreated', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('excerpt', XMLDB_TYPE_TEXT, null, null, XMLDB_NOTNULL);
        $table->add_field('source', XMLDB_TYPE_CHAR, '5', null, XMLDB_NOTNULL);
        $table->add_field('requestid', XMLDB_TYPE_CHAR, '32', null, XMLDB_NOTNULL);
        $table->add_key('primary', XMLDB_KEY_PRIMARY, ['id']);
        $table->add_key('escalationid', XMLDB_KEY_FOREIGN, ['escalationid'], 'local_aitutor_escalation', ['id']);
        $table->add_index('requestid', XMLDB_INDEX_UNIQUE, ['requestid']);
        if (!$dbman->table_exists($table)) {
            $dbman->create_table($table);
        }

        $table = new xmldb_table('local_aitutor_escalation');
        $previous = 'noticeversion';
        foreach (['lastnotifiedevent', 'noticeevent', 'lastnotifiedat', 'notificationdue'] as $name) {
            $field = new xmldb_field($name, XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, null, '0', $previous);
            if (!$dbman->field_exists($table, $field)) {
                $dbman->add_field($table, $field);
            }
            $previous = $name;
        }
        $index = new xmldb_index('notificationdue', XMLDB_INDEX_NOTUNIQUE, ['notificationdue']);
        if (!$dbman->index_exists($table, $index)) {
            $dbman->add_index($table, $index);
        }

        $now = time();
        $records = $DB->get_recordset('local_aitutor_escalation');
        foreach ($records as $row) {
            $eventid = $DB->get_field('local_aitutor_escalation_event', 'id', ['escalationid' => $row->id]);
            if (!$eventid) {
                $eventid = $DB->insert_record('local_aitutor_escalation_event', (object) [
                    'escalationid' => $row->id,
                    // The old excerpt and request ID described the most recent report.
                    'timecreated' => $row->timemodified,
                    'excerpt' => $row->excerpt,
                    'source' => 'tool', // The old schema did not record the source.
                    'requestid' => $row->requestid,
                ]);
            }
            $DB->update_record('local_aitutor_escalation', (object) [
                'id' => $row->id,
                'lastnotifiedevent' => $row->notified ? $eventid : 0,
                'noticeevent' => $row->notified ? 0 : $eventid,
                'lastnotifiedat' => $row->notified ? $row->timemodified : 0,
                'notificationdue' => $row->notified ? 0 : $now,
            ]);
        }
        $records->close();
        upgrade_plugin_savepoint(true, 2026121501, 'local', 'aitutor');
    }

    if ($oldversion < 2026121502) {
        $table = new xmldb_table('local_aitutor_escalation');
        foreach (['excerpt', 'requestid', 'notified'] as $name) {
            $field = new xmldb_field($name);
            if ($dbman->field_exists($table, $field)) {
                $dbman->drop_field($table, $field);
            }
        }
        upgrade_plugin_savepoint(true, 2026121502, 'local', 'aitutor');
    }

    if ($oldversion < 2026121503) {
        $table = new xmldb_table('local_aitutor_exam');
        $table->add_field('id', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL, XMLDB_SEQUENCE);
        $table->add_field('cmid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('courseid', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_field('created', XMLDB_TYPE_INTEGER, '10', null, XMLDB_NOTNULL);
        $table->add_key('primary', XMLDB_KEY_PRIMARY, ['id']);
        $table->add_key('cmid', XMLDB_KEY_FOREIGN_UNIQUE, ['cmid'], 'course_modules', ['id']);
        $table->add_key('courseid', XMLDB_KEY_FOREIGN, ['courseid'], 'course', ['id']);
        if (!$dbman->table_exists($table)) {
            $dbman->create_table($table);
        }
        upgrade_plugin_savepoint(true, 2026121503, 'local', 'aitutor');
    }

    return true;
}
