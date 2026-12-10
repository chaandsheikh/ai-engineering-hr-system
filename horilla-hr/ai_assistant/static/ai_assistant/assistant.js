(function () {
    "use strict";

    var root = document.getElementById("ai-assistant");
    if (!root || root.dataset.ready) {
        return;
    }
    root.dataset.ready = "1";

    var button = root.querySelector(".ai-assistant__button");
    var panel = root.querySelector(".ai-assistant__panel");
    var closeButton = root.querySelector(".ai-assistant__close");
    var list = root.querySelector(".ai-assistant__messages");
    var form = root.querySelector(".ai-assistant__form");
    var input = root.querySelector(".ai-assistant__input");
    var send = root.querySelector(".ai-assistant__send");
    var mic = root.querySelector(".ai-assistant__mic");
    var muteButton = root.querySelector(".ai-assistant__mute");
    var statusLine = root.querySelector(".ai-assistant__status");
    var statusMsg = root.querySelector(".ai-assistant__status-msg");
    var countdown = root.querySelector(".ai-assistant__countdown");

    function addMessage(text, kind) {
        var item = document.createElement("li");
        item.className = "ai-assistant__msg ai-assistant__msg--" + kind;
        item.textContent = text; // never innerHTML: replies are plain text
        list.appendChild(item);
        list.scrollTop = list.scrollHeight;
        return item;
    }

    // The policy sections an answer rests on. Shown, never read aloud.
    function addSources(sources) {
        if (!sources || !sources.length) {
            return;
        }
        var item = document.createElement("li");
        item.className = "ai-assistant__sources";
        sources.forEach(function (s) {
            var line = document.createElement("div");
            line.textContent =
                s.document + " v" + s.version +
                (s.section ? ", section " + s.section : "") +
                (s.title ? ": " + s.title : "");
            item.appendChild(line);
        });
        list.appendChild(item);
        list.scrollTop = list.scrollHeight;
    }

    // The link to the Policy documents page, for publishers. Only a convenience: the page and
    // every call behind it check the permission themselves.
    var policiesLink = root.querySelector(".ai-assistant__policies");
    var accessAsked = false;

    function showPoliciesLink() {
        accessAsked = true;
        fetch(root.dataset.policiesAccessUrl, { credentials: "same-origin" })
            .then(function (response) {
                return response.ok ? response.json() : {};
            })
            .then(function (data) {
                policiesLink.hidden = data.can_publish !== true;
            })
            .catch(function () {});
    }

    var historyLoaded = false;

    function loadHistory() {
        // The user's own recent messages; the bridge adds who they are, never the page.
        historyLoaded = true;
        fetch(root.dataset.historyUrl, { credentials: "same-origin" })
            .then(function (response) {
                return response.ok ? response.json() : { messages: [] };
            })
            .then(function (data) {
                (data.messages || []).forEach(function (m) {
                    addMessage(m.content, m.role === "user" ? "user" : "bot");
                });
            })
            .catch(function () {});
    }

    // ---- clear chat: deletes the user's own stored messages, not just what is on screen --

    var clearButton = root.querySelector(".ai-assistant__clear");

    function answerPending() {
        // An answer that arrives after clearing would be stored again.
        return Array.prototype.some.call(list.children, function (item) {
            return item.textContent === "...";
        });
    }

    var clearArmed = false;
    var clearTimer = null;

    function armClear(on) {
        clearArmed = on;
        clearTimeout(clearTimer);
        clearButton.textContent = on ? "Yes, clear it" : "Clear chat";
        if (on) {
            clearTimer = setTimeout(function () {
                armClear(false);
                setStatus("");
            }, 6000);
        }
    }

    clearButton.addEventListener("click", function () {
        if (recorder || answerPending()) {
            setStatus("Please wait for the answer, then clear the chat.");
            return;
        }
        // Asked on the button itself: Horilla replaces window.confirm() with one that never says yes.
        if (!clearArmed) {
            armClear(true);
            setStatus("This deletes your messages for good. Click again to clear them.");
            return;
        }
        armClear(false);
        setStatus("");
        if (canSpeak) {
            window.speechSynthesis.cancel();
        }
        var micWasDisabled = mic.disabled; // the browser may have blocked it
        clearButton.disabled = true;
        send.disabled = true;
        mic.disabled = true;
        fetch(root.dataset.historyUrl, {
            method: "DELETE",
            credentials: "same-origin",
            headers: { "X-CSRFToken": root.dataset.csrf },
        })
            .then(readJson)
            .then(function (result) {
                if (!result.ok) {
                    throw new Error();
                }
                list.textContent = "";
                setStatus("Chat cleared.");
            })
            .catch(function () {
                setStatus("The chat could not be cleared. Please try again.");
            })
            .finally(function () {
                clearButton.disabled = false;
                send.disabled = false;
                mic.disabled = micWasDisabled;
                input.focus();
            });
    });

    function open() {
        if (!historyLoaded) {
            loadHistory();
        }
        if (!accessAsked) {
            showPoliciesLink();
        }
        panel.hidden = false;
        button.setAttribute("aria-expanded", "true");
        input.focus();
    }

    function close() {
        cancelRecording();
        panel.hidden = true;
        button.setAttribute("aria-expanded", "false");
        button.focus();
    }

    button.addEventListener("click", function () {
        if (panel.hidden) {
            open();
        } else {
            close();
        }
    });
    closeButton.addEventListener("click", close);
    document.addEventListener("keydown", function (event) {
        if (event.key !== "Escape" || panel.hidden) {
            return;
        }
        if (recorder) {
            // While recording, Escape cancels the recording (nothing is sent), not the panel.
            event.preventDefault();
            cancelRecording();
            setStatus("Recording cancelled. Nothing was sent.");
            mic.focus();
            return;
        }
        close();
    });

    // ---- shared answer handling (typed and spoken) ------------------------------------

    function readJson(response) {
        return response.json().then(
            function (data) {
                return { ok: response.ok, data: data };
            },
            function () {
                return { ok: false, data: {} };
            }
        );
    }

    function showResult(result, pending, spoken) {
        pending.remove();
        if (result.ok && result.data.reply) {
            addMessage(result.data.reply, "bot");
            addSources(result.data.sources);
            if (spoken) {
                speak(result.data.reply);
            }
        } else {
            addMessage(
                result.data.error ||
                    "Something went wrong. Please refresh the page and try again.",
                "error"
            );
        }
    }

    // ---- spoken replies (browser speechSynthesis; mute remembered for the session) ------

    var MUTE_KEY = "aiAssistantMuted";
    var canSpeak = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

    function isMuted() {
        try {
            return window.sessionStorage.getItem(MUTE_KEY) === "1";
        } catch (e) {
            return false;
        }
    }

    function renderMute() {
        var muted = isMuted();
        muteButton.setAttribute("aria-pressed", muted ? "true" : "false");
        muteButton.setAttribute("aria-label", muted ? "Unmute spoken replies" : "Mute spoken replies");
        muteButton.title = muted ? "Spoken replies are muted" : "Mute spoken replies";
        muteButton.innerHTML = muted ? "&#128263;" : "&#128266;";
    }

    function speak(text) {
        if (!canSpeak || isMuted()) {
            return;
        }
        window.speechSynthesis.cancel();
        var utterance = new SpeechSynthesisUtterance(text);
        utterance.lang = "en-GB";
        window.speechSynthesis.speak(utterance);
    }

    if (canSpeak) {
        muteButton.hidden = false;
        renderMute();
        muteButton.addEventListener("click", function () {
            try {
                window.sessionStorage.setItem(MUTE_KEY, isMuted() ? "0" : "1");
            } catch (e) {}
            if (isMuted()) {
                window.speechSynthesis.cancel();
            }
            renderMute();
        });
    }

    // ---- voice input (MediaRecorder; recording starts only on a click) ------------------

    var MAX_SECONDS = 30;
    var recorder = null;
    var stream = null;
    var chunks = [];
    var cancelled = false;
    var stopTimer = null;
    var tickTimer = null;

    function pickMimeType() {
        if (!window.MediaRecorder || !MediaRecorder.isTypeSupported) {
            return null;
        }
        var types = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
        for (var i = 0; i < types.length; i++) {
            if (MediaRecorder.isTypeSupported(types[i])) {
                return types[i];
            }
        }
        return null;
    }

    var mimeType = pickMimeType();
    var canRecord = !!(
        root.dataset.voiceUrl &&
        navigator.mediaDevices &&
        navigator.mediaDevices.getUserMedia &&
        mimeType
    );

    // Screen readers hear only the message (start, stop, errors); the countdown is visual.
    function setStatus(text) {
        statusMsg.textContent = text || "";
        countdown.textContent = "";
        statusLine.hidden = !text;
    }

    function setRecordingUi(on) {
        mic.classList.toggle("ai-assistant__mic--recording", on);
        mic.setAttribute("aria-pressed", on ? "true" : "false");
        mic.setAttribute(
            "aria-label",
            on ? "Stop recording and send" : "Ask by voice: start recording"
        );
        input.disabled = on;
        send.disabled = on;
    }

    function releaseMic() {
        clearTimeout(stopTimer);
        clearInterval(tickTimer);
        if (stream) {
            stream.getTracks().forEach(function (track) {
                track.stop();
            });
        }
        stream = null;
        recorder = null;
        setRecordingUi(false);
    }

    function cancelRecording() {
        if (!recorder) {
            return;
        }
        cancelled = true;
        try {
            recorder.stop();
        } catch (e) {}
        chunks = [];
        releaseMic();
    }

    function disableMic(message) {
        mic.disabled = true;
        mic.title = message;
        mic.setAttribute("aria-label", message);
        setStatus(message);
    }

    function sendAudio(blob) {
        var pending = addMessage("(transcribing your question...)", "user");
        var waiting = addMessage("...", "bot");
        mic.disabled = true;
        fetch(root.dataset.voiceUrl, {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": blob.type || mimeType, "X-CSRFToken": root.dataset.csrf },
            body: blob,
        })
            .then(readJson)
            .then(function (result) {
                if (result.ok && result.data.outcome === "answered") {
                    pending.textContent = result.data.transcript;
                } else {
                    pending.remove();
                }
                showResult(result, waiting, true);
            })
            .catch(function () {
                pending.remove();
                waiting.remove();
                addMessage("Could not reach Horilla. Check your connection.", "error");
            })
            .finally(function () {
                mic.disabled = false;
                mic.focus();
            });
    }

    function startRecording() {
        setStatus("");
        if (canSpeak) {
            window.speechSynthesis.cancel(); // do not record our own voice
        }
        navigator.mediaDevices
            .getUserMedia({ audio: true })
            .then(function (s) {
                stream = s;
                chunks = [];
                cancelled = false;
                recorder = new MediaRecorder(stream, { mimeType: mimeType });
                recorder.addEventListener("dataavailable", function (event) {
                    if (event.data && event.data.size) {
                        chunks.push(event.data);
                    }
                });
                recorder.addEventListener("stop", function () {
                    var blob = new Blob(chunks, { type: mimeType });
                    chunks = [];
                    var wasCancelled = cancelled;
                    releaseMic();
                    if (!wasCancelled && blob.size) {
                        setStatus("");
                        sendAudio(blob);
                    }
                });
                recorder.start();
                setRecordingUi(true);
                var started = Date.now();
                setStatus("Recording. Click the microphone to send, Esc to cancel.");
                var tick = function () {
                    var left = MAX_SECONDS - Math.floor((Date.now() - started) / 1000);
                    countdown.textContent = "(" + left + "s left)";
                };
                tick();
                tickTimer = setInterval(tick, 1000);
                // Stop a little before the limit so the clip is always under 30 seconds.
                stopTimer = setTimeout(stopRecording, MAX_SECONDS * 1000 - 500);
            })
            .catch(function (error) {
                releaseMic();
                if (error && (error.name === "NotAllowedError" || error.name === "SecurityError")) {
                    disableMic("Microphone access is blocked. You can still type your question.");
                } else {
                    setStatus("No microphone was found. You can still type your question.");
                }
            });
    }

    function stopRecording() {
        if (recorder && recorder.state === "recording") {
            recorder.stop();
        }
    }

    if (canRecord) {
        mic.hidden = false;
        mic.addEventListener("click", function () {
            if (recorder) {
                stopRecording();
            } else {
                startRecording();
            }
        });
    }

    form.addEventListener("submit", function (event) {
        event.preventDefault();
        var message = input.value.trim();
        if (!message) {
            return;
        }
        setStatus("");
        addMessage(message, "user");
        input.value = "";
        send.disabled = true;
        var pending = addMessage("...", "bot");

        fetch(root.dataset.askUrl, {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": root.dataset.csrf,
            },
            body: JSON.stringify({ message: message }),
        })
            .then(readJson)
            .then(function (result) {
                showResult(result, pending, false);
            })
            .catch(function () {
                pending.remove();
                addMessage("Could not reach Horilla. Check your connection.", "error");
            })
            .finally(function () {
                send.disabled = false;
                input.focus();
            });
    });
})();
