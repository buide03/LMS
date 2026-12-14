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

namespace local_aitutor\local;

/**
 * Course-scoped KC mappings for Moodle questions.
 *
 * @package    local_aitutor
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
final class question_kcs {
    /**
     * Find the ordered knowledge components linked to a question in the course.
     *
     * @param int $courseid Course ID.
     * @param int $questionid Question ID.
     * @return string[] Unique KC codes.
     */
    public static function for_question(int $courseid, int $questionid): array {
        global $DB;

        $sql = "SELECT kc.id, kc.code
                  FROM {local_aitutor_kc_question} kq
                  JOIN {local_aitutor_kc} kc ON kc.id = kq.kcid
                 WHERE kq.questionid = :questionid
                   AND kc.courseid = :courseid
              ORDER BY kc.sortorder ASC, kc.code ASC, kc.id ASC";
        $records = $DB->get_records_sql($sql, [
            'questionid' => $questionid,
            'courseid' => $courseid,
        ]);
        return array_values(array_unique(array_column($records, 'code')));
    }
}
