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
 * Scheduled task delivering study schedule reminder notifications.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

namespace local_aitutor\task;

use core\task\scheduled_task;
use local_aitutor\local\study_planner;

/**
 * Checks upcoming VCS study milestones and notifies learners ahead of their study slot.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class send_study_reminders extends scheduled_task {
    /**
     * Return the task name for the cron administration page.
     *
     * @return string Localised task name.
     */
    public function get_name(): string {
        return get_string('planner_task_send_reminders', 'local_aitutor');
    }

    /**
     * Send due reminder notifications for scheduled study sessions.
     */
    public function execute(): void {
        study_planner::send_due_reminders();
    }
}
