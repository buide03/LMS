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
 * Browser steps for Tutor chat and feedback.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

/**
 * Simulate agent responses while exercising the real widget and Moodle token service.
 *
 * @package    local_aitutor
 * @category   test
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */
class behat_local_aitutor extends behat_base {
    /**
     * Replace agent fetches with deterministic responses in this browser session.
     *
     * @Given /^Tutor chat and feedback use a simulated agent$/
     */
    public function mock_tutor_agent(): void {
        $this->getSession()->executeScript(<<<'JS'
            const realFetch = window.fetch.bind(window);
            const traceId = '1db24300-bd3e-476e-a7fa-14c2116d4e09';
            const fixture = {chat: [], feedback: [], traceId};
            window.tutorFeedbackFixture = fixture;
            window.fetch = async(url, options) => {
                const path = new URL(url, window.location.href).pathname;
                if (path === '/tutor/chat') {
                    fixture.chat.push(options.headers.Authorization);
                    const reply = [
                        ['Reply without a trace', {}],
                        ['Fallback reply', {trace_id: traceId, feedback_available: false}],
                        ['Traced reply', {trace_id: traceId}],
                    ][fixture.chat.length - 1];
                    const stream = 'event: delta\ndata: ' + JSON.stringify(reply[0]) + '\n\n'
                        + 'event: done\ndata: ' + JSON.stringify(reply[1]) + '\n\n';
                    return new Response(stream, {headers: {'Content-Type': 'text/event-stream', 'X-Trace-Id': traceId}});
                }
                if (path === '/tutor/feedback') {
                    fixture.feedback.push({
                        token: options.headers.Authorization,
                        method: options.method,
                        payload: JSON.parse(options.body),
                    });
                    if (fixture.feedback.length === 1) {
                        return new Response(null, {status: 401});
                    }
                    if (fixture.feedback.length === 3) {
                        throw new TypeError('Simulated network error');
                    }
                    return new Response('{"ok":true}', {headers: {'Content-Type': 'application/json'}});
                }
                return realFetch(url, options);
            };
            JS);
    }

    /**
     * Verify the feedback request bodies and that the retry used a fresh token.
     *
     * @Then /^Tutor ratings were posted for the traced reply with fresh tokens$/
     */
    public function verify_tutor_ratings(): void {
        $valid = $this->getSession()->evaluateScript(<<<'JS'
            (() => {
                const fixture = window.tutorFeedbackFixture;
                const tokens = [...fixture.chat, ...fixture.feedback.map(request => request.token)];
                const up = {trace_id: fixture.traceId, rating: 'up', comment: null};
                const down = {trace_id: fixture.traceId, rating: 'down', comment: 'Please give an example'};
                const expected = [up, up, down, down];
                return fixture.chat.length === 3 && fixture.feedback.length === expected.length
                    && new Set(tokens).size === tokens.length && tokens.every(token => token?.startsWith('Bearer '))
                    && fixture.feedback.every(({method, payload}, index) =>
                        method === 'POST' && JSON.stringify(payload) === JSON.stringify(expected[index]));
            })()
            JS);
        if (!$valid) {
            throw new \Behat\Mink\Exception\ExpectationException(
                'Unexpected Tutor requests.',
                $this->getSession()->getDriver(),
            );
        }
    }
}
