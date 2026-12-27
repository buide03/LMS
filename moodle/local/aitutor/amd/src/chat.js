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
// along with Moodle.  If not, see <http://www.gnu.org/licenses/>.

/**
 * Floating 3D mascot Tutor chat and live character state controller for Moodle Book and Quiz.
 *
 * @module     local_aitutor/chat
 * @copyright  2026 LMS
 * @license    http://www.gnu.org/copyleft/gpl.html GNU GPL v3 or later
 */

import {call} from 'core/ajax';
import {getStrings} from 'core/str';
import {notifyFilterContentUpdated} from 'core_filters/events';

const displayMath = /\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]/g;
const inlineTokens = new RegExp([
    String.raw`(\$\$.+?\$\$|\\\[.+?\\\]|\$[^$\n]+\$|\\\(.+?\\\))`,
    String.raw`\[([^\]\n]+)\]\(lesson:([1-9]\d*)#([^\s)#]+)\)`,
    String.raw`\*\*([^*\n]+)\*\*`,
].join('|'), 'g');

/**
 * Render supported inline Markdown and TeX syntax into DOM nodes.
 *
 * @param {ParentNode} parent Destination node
 * @param {string} text Untrusted assistant text
 * @param {object} context Activity context
 * @param {boolean} [bold=true] Whether to recognise bold markup
 */
const appendInline = (parent, text, context, bold = true) => {
    let offset = 0;
    for (const match of text.matchAll(inlineTokens)) {
        const [token, math, label, cmid, anchor, emphasis] = match;
        parent.append(text.slice(offset, match.index));
        if (math) {
            const equation = document.createElement('span');
            equation.className = 'filter_mathjaxloader_equation';
            if (math.startsWith('$$')) {
                equation.textContent = '\\[' + math.slice(2, -2) + '\\]';
            } else if (math.startsWith('$')) {
                equation.textContent = '\\(' + math.slice(1, -1) + '\\)';
            } else {
                equation.textContent = math;
            }
            parent.append(equation);
        } else if (label) {
            const link = document.createElement('a');
            const url = new URL(context.bookUrl);
            url.searchParams.set('id', cmid);
            const chapterId = context.chapterIds?.[cmid + '#' + anchor];
            if (chapterId) {
                url.searchParams.set('chapterid', chapterId);
            }
            if (Number(cmid) === context.cmid && document.getElementById(anchor)) {
                link.dataset.lessonAnchor = anchor;
                link.href = '#' + encodeURIComponent(anchor);
            } else {
                link.href = url.href + '#' + encodeURIComponent(anchor);
            }
            link.textContent = label;
            parent.append(link);
        } else if (bold) {
            const strong = document.createElement('strong');
            appendInline(strong, emphasis, context, false);
            parent.append(strong);
        } else {
            parent.append(token);
        }
        offset = match.index + token.length;
    }
    parent.append(text.slice(offset));
};

/**
 * Render Markdown as text nodes and a small set of fixed HTML elements.
 *
 * @param {HTMLElement} message Assistant message node
 * @param {string} text Accumulated assistant text
 * @param {object} context Activity context
 */
const renderMarkdown = (message, text, context) => {
    const content = document.createDocumentFragment();
    let list = null;
    // Keep a multi-line display equation together while rendering Markdown line by line.
    const lines = text.replace(displayMath, math => math.replace(/\r?\n/g, ' ')).split(/\r?\n/);
    for (const line of lines) {
        const item = line.match(/^\s*(?:([-+*])|(\d+)\.)\s+(.+)$/);
        if (item) {
            const tag = item[2] ? 'ol' : 'ul';
            if (list?.localName !== tag) {
                list = document.createElement(tag);
                if (item[2]) {
                    list.start = Number(item[2]);
                }
                content.append(list);
            }
            const entry = document.createElement('li');
            appendInline(entry, item[3], context);
            list.append(entry);
        } else {
            if (list === null && content.hasChildNodes()) {
                content.append(document.createElement('br'));
            }
            list = null;
            appendInline(content, line, context);
        }
    }
    message.replaceChildren(content);
};

/**
 * Read SSE lines, including split UTF-8 and CRLF across stream chunks.
 *
 * @param {ReadableStream} stream Agent response body
 * @param {function(string): void} onText Callback for response fragments
 * @returns {Promise<{traceId: string, canRate: boolean}|null>} Trace information from the completion event
 */
const readEventStream = async(stream, onText) => {
    const reader = stream.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let eventType = 'message';
    let data = [];
    try {
        let done = false;
        while (!done) {
            const chunk = await reader.read();
            done = chunk.done;
            buffer += decoder.decode(chunk.value, {stream: !done});
            // A CR at the end of a chunk might belong to a CRLF split across chunks.
            const lineEndings = done ? /\r\n|[\r\n]/g : /\r\n|\n|\r(?!$)/g;
            let offset = 0;
            for (const lineEnding of buffer.matchAll(lineEndings)) {
                const line = buffer.slice(offset, lineEnding.index);
                offset = lineEnding.index + lineEnding[0].length;
                if (line === '') {
                    if (eventType === 'error') {
                        throw new Error('Tutor stream error');
                    }
                    if (eventType === 'done') {
                        try {
                            const completion = JSON.parse(data.join('\n'));
                            const traceId = completion?.trace_id;
                            return typeof traceId === 'string'
                                ? {traceId, canRate: completion.feedback_available !== false} : null;
                        } catch {
                            return null;
                        }
                    }
                    if (data.length && (eventType === 'message' || eventType === 'delta')) {
                        const payload = data.join('\n');
                        onText(payload.startsWith('"') && payload.endsWith('"') ? JSON.parse(payload) : payload);
                    }
                    eventType = 'message';
                    data = [];
                } else if (line.startsWith('data:')) {
                    data.push(line.slice(5).replace(/^ /, ''));
                } else if (line.startsWith('event:')) {
                    eventType = line.slice(6).replace(/^ /, '');
                }
            }
            buffer = buffer.slice(offset);
        }
        throw new Error('Tutor stream ended before completion');
    } finally {
        await reader.cancel().catch(() => undefined);
    }
};

/**
 * Post to the agent with a fresh token, retrying once if the token is rejected.
 *
 * @param {Function} getToken Issues a single-use JWT and returns the agent URL
 * @param {string} route Tutor endpoint name
 * @param {object} payload JSON request body
 * @param {string} accept Expected media type
 * @param {AbortSignal} signal Signal used to bound the request duration
 * @returns {Promise<Response>}
 */
const postTutor = async(getToken, route, payload, accept, signal) => {
    const send = async() => {
        const credentials = await getToken();
        const url = new URL(credentials.agent_url);
        if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password) {
            throw new Error('Invalid Tutor URL');
        }
        url.pathname = url.pathname.replace(/\/+$/, '') + '/tutor/' + route;
        url.search = '';
        url.hash = '';
        return fetch(url, {
            method: 'POST',
            headers: {
                'Accept': accept,
                'Authorization': 'Bearer ' + credentials.token,
                'Content-Type': 'application/json',
            },
            body: JSON.stringify(payload),
            credentials: 'omit',
            redirect: 'error',
            cache: 'no-store',
            signal,
        });
    };
    const response = await send();
    if (response.status === 401) {
        await response.body?.cancel();
        return send();
    }
    return response;
};

/**
 * Add rating controls beneath a completed reply.
 *
 * @param {HTMLElement} reply The bot reply
 * @param {string} traceId ID of the completed turn
 * @param {Function} getToken Issues a single-use JWT and returns the agent URL
 * @param {object} labels Localized feedback strings
 */
const addFeedback = (reply, traceId, getToken, labels) => {
    const feedback = document.createElement('div');
    feedback.className = 'local-aitutor-feedback';
    const up = document.createElement('button');
    up.type = 'button';
    up.textContent = '👍';
    up.setAttribute('aria-label', labels.up);
    up.setAttribute('aria-pressed', 'false');
    const down = document.createElement('button');
    down.type = 'button';
    down.textContent = '👎';
    down.setAttribute('aria-label', labels.down);
    down.setAttribute('aria-pressed', 'false');
    down.setAttribute('aria-expanded', 'false');
    const status = document.createElement('span');
    status.setAttribute('role', 'status');

    const form = document.createElement('form');
    form.hidden = true;
    const comment = document.createElement('textarea');
    comment.name = 'feedback_comment';
    comment.rows = 2;
    comment.maxLength = 500;
    comment.placeholder = labels.comment;
    comment.setAttribute('aria-label', labels.comment);
    const send = document.createElement('button');
    send.type = 'submit';
    send.textContent = labels.send;
    form.append(comment, send);
    feedback.append(up, down, status, form);
    reply.append(feedback);

    const submit = async(rating, text) => {
        if (send.disabled) {
            return;
        }
        up.disabled = down.disabled = send.disabled = comment.disabled = true;
        status.textContent = '';
        const controller = new AbortController();
        const timer = window.setTimeout(() => controller.abort(), 15000);
        try {
            const payload = {trace_id: traceId, rating, comment: text};
            const response = await postTutor(getToken, 'feedback', payload, 'application/json', controller.signal);
            if (!response.ok || (await response.json())?.ok !== true) {
                throw new Error('Invalid Tutor feedback response');
            }
            up.setAttribute('aria-pressed', String(rating === 'up'));
            down.setAttribute('aria-pressed', String(rating === 'down'));
            down.setAttribute('aria-expanded', 'false');
            form.hidden = true;
            comment.value = '';
            status.textContent = labels.thanks;
        } catch {
            status.textContent = labels.error;
        } finally {
            window.clearTimeout(timer);
            up.disabled = down.disabled = send.disabled = comment.disabled = false;
        }
    };
    up.addEventListener('click', () => submit('up', null));
    down.addEventListener('click', () => {
        status.textContent = '';
        form.hidden = false;
        down.setAttribute('aria-expanded', 'true');
        comment.focus();
        comment.scrollIntoView({block: 'nearest'});
    });
    form.addEventListener('submit', event => {
        event.preventDefault();
        void submit('down', comment.value.trim() || null);
    });
};

/**
 * Find a Moodle quiz slot from the question element or its fragment.
 *
 * @param {string} id Moodle question DOM ID
 * @returns {number} Slot number, or 0 if no question was identified
 */
const slotFromId = id => Number(/^question-\d+-([1-9]\d*)$/.exec(id)?.[1] ?? 0);

/**
 * Track the last question the learner interacted with on the quiz page.
 *
 * @returns {function(): number} The active slot getter
 */
const trackQuizSlot = () => {
    const quiz = document.getElementById('region-main') ?? document;
    const slotFromHash = () => {
        const question = document.getElementById(window.location.hash.slice(1));
        return question?.classList.contains('que') && quiz.contains(question) ? slotFromId(question.id) : 0;
    };
    let slot = slotFromHash() || slotFromId(quiz.querySelector('.que[id^="question-"]')?.id);

    const selectQuestion = event => {
        const selected = slotFromId(event.target.closest('.que[id]')?.id);
        if (selected) {
            slot = selected;
        }
    };
    quiz.addEventListener('focusin', selectQuestion);
    quiz.addEventListener('click', selectQuestion);
    window.addEventListener('hashchange', () => {
        slot = slotFromHash() || slot;
    });
    return () => slot;
};

/**
 * Add a chat turn to the visible conversation and scroll the dialogue container.
 *
 * @param {HTMLElement} messages Chat log
 * @param {HTMLElement} scrollBox Outer scrollable dialogue region
 * @param {string} className Styling for the turn
 * @param {string} [text=''] Plain message text
 * @returns {HTMLElement} The new message node
 */
const addMessage = (messages, scrollBox, className, text = '') => {
    const message = document.createElement('div');
    message.className = className;
    message.textContent = text;
    messages.append(message);
    scrollBox.scrollTop = scrollBox.scrollHeight;
    return message;
};

/**
 * Attach 3D pointer-tilt parallax variables (--mx, --my) to the corner mascot button.
 *
 * @param {HTMLElement} launcher Corner launcher button
 */
const bindMascotParallax = launcher => {
    launcher.addEventListener('pointermove', event => {
        const rect = launcher.getBoundingClientRect();
        if (!rect.width || !rect.height) {
            return;
        }
        const mx = Math.max(-1, Math.min(1, ((event.clientX - rect.left) / rect.width) * 2 - 1));
        const my = Math.max(-1, Math.min(1, ((event.clientY - rect.top) / rect.height) * 2 - 1));
        launcher.style.setProperty('--mx', mx.toFixed(3));
        launcher.style.setProperty('--my', my.toFixed(3));
    });
    launcher.addEventListener('pointerleave', () => {
        launcher.style.setProperty('--mx', '0');
        launcher.style.setProperty('--my', '0');
    });
};

/**
 * Initialise the widget for the current activity.
 *
 * @param {object} context Activity information supplied by the Moodle footer
 */
export const init = async(context) => {
    const widget = document.getElementById('local-aitutor-chat');
    if (!widget) {
        return;
    }
    const panel = widget.querySelector('#local-aitutor-panel');
    const open = widget.querySelector('[data-action="open"]');
    const close = widget.querySelector('[data-action="close"]');
    const messages = widget.querySelector('[data-region="messages"]');
    const scrollBox = widget.querySelector('[data-region="scroll"]') ?? messages;
    const quickPrompts = widget.querySelector('[data-region="quick-prompts"]');
    const mascotStateEl = widget.querySelector('[data-region="mascot-state"]');
    const form = widget.querySelector('form');
    const input = form.elements.message;
    const send = form.querySelector('[type="submit"]');
    const status = form.querySelector('[data-region="status"]');
    const examLock = widget.querySelector('[data-region="exam-lock"]');
    const [
        waitingText,
        errorText,
        idleText,
        listeningText,
        thinkingText,
        speakingText,
        feedbackUp,
        feedbackDown,
        feedbackComment,
        feedbackSend,
        feedbackThanks,
        feedbackError,
    ] = await getStrings([
        {key: 'chat_waiting', component: 'local_aitutor'},
        {key: 'chat_error', component: 'local_aitutor'},
        {key: 'chat_state_idle', component: 'local_aitutor'},
        {key: 'chat_state_listening', component: 'local_aitutor'},
        {key: 'chat_state_thinking', component: 'local_aitutor'},
        {key: 'chat_state_speaking', component: 'local_aitutor'},
        {key: 'chat_feedback_up', component: 'local_aitutor'},
        {key: 'chat_feedback_down', component: 'local_aitutor'},
        {key: 'chat_feedback_comment', component: 'local_aitutor'},
        {key: 'chat_send', component: 'local_aitutor'},
        {key: 'chat_feedback_thanks', component: 'local_aitutor'},
        {key: 'chat_feedback_error', component: 'local_aitutor'},
    ]);
    const feedbackLabels = {
        up: feedbackUp, down: feedbackDown, comment: feedbackComment,
        send: feedbackSend, thanks: feedbackThanks, error: feedbackError,
    };
    const stateLabels = {
        idle: idleText,
        listening: listeningText,
        thinking: thinkingText,
        speaking: speakingText,
    };
    const setMascotState = state => {
        widget.dataset.mascotState = state;
        if (mascotStateEl && stateLabels[state]) {
            mascotStateEl.textContent = stateLabels[state];
        }
    };

    const sessionId = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
    const getSlot = context.attemptId ? trackQuizSlot() : () => 0;
    let busy = false;

    bindMascotParallax(open);

    const setPanel = visible => {
        panel.hidden = !visible;
        open.hidden = visible;
        open.setAttribute('aria-expanded', String(visible));
        if (!visible && !busy) {
            setMascotState('idle');
        }
        (visible ? input : open).focus();
    };
    const getToken = () => call([{methodname: 'local_aitutor_get_token', args: {cmid: context.cmid}}],
        true, true, true, 15000)[0];
    const showFailure = error => {
        if (error?.errorcode === 'error_exam_active') {
            examLock.hidden = false;
            status.textContent = '';
        } else {
            status.textContent = errorText;
        }
    };

    open.addEventListener('click', async() => {
        setPanel(true);
        if (send.disabled) {
            return;
        }
        send.disabled = true;
        try {
            // Refresh the exam lock when opening the panel. Each submit gets its own token.
            await getToken();
            examLock.hidden = true;
            status.textContent = '';
        } catch (error) {
            showFailure(error);
        } finally {
            send.disabled = false;
        }
    });
    close.addEventListener('click', () => setPanel(false));
    panel.addEventListener('keydown', event => {
        if (event.key === 'Escape') {
            setPanel(false);
        }
    });
    messages.addEventListener('click', event => {
        const link = event.target.closest('[data-lesson-anchor]');
        if (link) {
            event.preventDefault();
            document.getElementById(link.dataset.lessonAnchor)?.scrollIntoView();
        }
    });

    input.addEventListener('input', () => {
        if (!busy) {
            setMascotState(input.value.trim() ? 'listening' : 'idle');
        }
    });
    input.addEventListener('blur', () => {
        if (!busy && !input.value.trim()) {
            setMascotState('idle');
        }
    });
    input.addEventListener('keydown', event => {
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
            event.preventDefault();
            if (!send.disabled && input.value.trim()) {
                form.requestSubmit();
            }
        }
    });

    if (quickPrompts) {
        quickPrompts.addEventListener('click', event => {
            const chip = event.target.closest('[data-quick-prompt]');
            if (!chip || send.disabled) {
                return;
            }
            input.value = chip.dataset.quickPrompt || '';
            if (input.value.trim()) {
                form.requestSubmit();
            }
        });
    }

    form.addEventListener('submit', async event => {
        event.preventDefault();
        const text = input.value.trim();
        if (!text || send.disabled) {
            return;
        }
        const payload = {session_id: sessionId, mode: context.mode, cmid: context.cmid, message: text};
        if (context.mode === 'reading') {
            const chapterId = Number(new URLSearchParams(window.location.search).get('chapterid')) || context.bookChapterId;
            const prefix = context.cmid + '#';
            const match = Object.entries(context.chapterIds ?? {}).find(
                ([key, id]) => id === chapterId && key.startsWith(prefix)
            );
            const anchor = match?.[0].slice(prefix.length);
            if (anchor) {
                payload.lesson_ref = {cmid: context.cmid, anchor};
            }
        }
        if (context.attemptId) {
            payload.attempt_id = context.attemptId;
            const slot = getSlot();
            if (slot) {
                payload.slot = slot;
            }
        }

        busy = true;
        send.disabled = true;
        setMascotState('thinking');
        status.textContent = waitingText;
        input.value = '';
        if (quickPrompts) {
            quickPrompts.hidden = true;
        }
        addMessage(messages, scrollBox, 'bg-light local-aitutor-turn local-aitutor-turn--user', text);
        const reply = addMessage(messages, scrollBox, 'local-aitutor-turn local-aitutor-turn--bot');
        const controller = new AbortController();
        const timer = window.setTimeout(() => controller.abort(), 90000);
        let answer = '';
        try {
            const response = await postTutor(getToken, 'chat', payload, 'text/event-stream', controller.signal);
            if (response.status === 403) {
                const failure = await response.json();
                if (failure.code === 'exam_active') {
                    throw Object.assign(new Error('Tutor exam lock'), {errorcode: 'error_exam_active'});
                }
                throw new Error('Invalid Tutor response');
            }
            const mediaType = response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase();
            if (!response.ok || mediaType !== 'text/event-stream' || !response.body) {
                await response.body?.cancel();
                throw new Error('Invalid Tutor response');
            }

            examLock.hidden = true;
            const headerTraceId = response.headers.get('X-Trace-Id');
            if (headerTraceId) {
                reply.dataset.traceId = headerTraceId;
            }
            const completion = await readEventStream(response.body, fragment => {
                if (!answer) {
                    setMascotState('speaking');
                }
                answer += fragment;
                renderMarkdown(reply, answer, context);
                scrollBox.scrollTop = scrollBox.scrollHeight;
            });
            if (completion?.traceId) {
                reply.dataset.traceId = completion.traceId;
            }
            notifyFilterContentUpdated([reply]);
            if (answer && completion?.canRate) {
                addFeedback(reply, completion.traceId, getToken, feedbackLabels);
            }
            scrollBox.scrollTop = scrollBox.scrollHeight;
            status.textContent = '';
        } catch (error) {
            if (!answer) {
                reply.remove();
                if (input.value === '') {
                    input.value = text;
                }
            }
            showFailure(error);
        } finally {
            window.clearTimeout(timer);
            busy = false;
            send.disabled = false;
            setMascotState(input.value.trim() ? 'listening' : 'idle');
        }
    });
    widget.hidden = false;
};
