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
 * Retry due AI Tutor escalation notifications.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\task;

use core\clock;
use core\di;
use core\task\scheduled_task;
use core_user;
use local_aitutor\local\escalation;

/**
 * Deliver outstanding events even if the agent no longer has the request.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class send_escalation_updates extends scheduled_task {
    /**
     * Return the task name for the cron administration page.
     *
     * @return string Task name.
     */
    public function get_name(): string {
        return get_string('escalation_task_send_updates', 'local_aitutor');
    }

    /**
     * Send pending notifications when their delivery time arrives.
     */
    public function execute(): void {
        global $DB;

        $table = 'local_aitutor_escalation';
        $due = $DB->get_records_select(
            $table,
            'notificationdue > 0 AND notificationdue <= ?',
            [di::get(clock::class)->time()],
            'notificationdue ASC, id ASC',
            'id, courseid, userid, reason',
        );
        foreach ($due as $scope) {
            try {
                $lock = escalation::lock_scope($scope);
                try {
                    $row = $DB->get_record($table, ['id' => $scope->id], '*', MUST_EXIST);
                    escalation::send_due($row, get_course($row->courseid), core_user::get_user($row->userid, '*', MUST_EXIST));
                } finally {
                    $lock->release();
                }
            } catch (\Exception $exception) {
                mtrace("Escalation {$scope->id} notification retry failed (" . get_class($exception) . ').');
            }
        }
    }
}
