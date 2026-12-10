(function () {
    "use strict";

    var root = document.getElementById("ai-policies");
    if (!root) {
        return;
    }
    var api = root.dataset.api;
    var drop = root.querySelector(".ai-policies__drop");
    var fileInput = root.querySelector(".ai-policies__file");
    var message = root.querySelector(".ai-policies__message");
    var body = root.querySelector("tbody");
    var dialog = root.querySelector("dialog");
    var form = dialog.querySelector("form");
    var formError = dialog.querySelector(".ai-policies__form-error");
    var info = {};
    var reviewing = null;
    var timer = null;

    // Everything from a document is shown with textContent, never as HTML.
    function el(tag, text, className) {
        var node = document.createElement(tag);
        if (text) {
            node.textContent = text;
        }
        if (className) {
            node.className = className;
        }
        return node;
    }

    function say(text) {
        message.textContent = text || "";
    }

    function call(method, path, options) {
        options = options || {};
        options.method = method;
        options.credentials = "same-origin";
        options.headers = options.headers || {};
        options.headers["X-CSRFToken"] = root.dataset.csrf;
        return fetch(api + path, options)
            .then(function (response) {
                return response.json().then(
                    function (data) {
                        if (!response.ok) {
                            throw new Error(data.error || "Something went wrong.");
                        }
                        return data;
                    },
                    function () {
                        throw new Error("Something went wrong. Please refresh the page.");
                    }
                );
            });
    }

    // ---- the list ------------------------------------------------------------------------

    function statusText(d) {
        if (d.status === "ready") {
            return "ready to review";
        }
        if (d.status === "failed") {
            return "failed: " + (d.failure || "unknown reason");
        }
        if (d.reindex) {
            return d.status + " (reindexing)";
        }
        if (d.status === "published" && d.superseded_from) {
            return "published until " + d.superseded_from;
        }
        return d.status;
    }

    function dates(d) {
        if (!d.effective_from) {
            return "";
        }
        return d.effective_from + " to " + (d.superseded_from || d.effective_to || "further notice");
    }

    function audience(d) {
        if (!d.effective_from) {
            return "";
        }
        return [
            d.audience === "hr" ? "HR only" : "All employees",
            d.offices.length ? d.offices.join(", ") : "all offices",
            d.contract_types.length ? d.contract_types.join(", ") : "all contract types",
        ].join("; ");
    }

    function action(label, name, run) {
        var button = el("button", label, "ai-policies__button ai-policies__button--plain");
        button.type = "button";
        button.setAttribute("aria-label", label + " " + name);
        button.addEventListener("click", run);
        return button;
    }

    // A dialog of our own: Horilla replaces window.confirm() with one that never says yes.
    function ask(question) {
        return new Promise(function (resolve) {
            var box = el("dialog", "", "ai-policies__dialog");
            var form = el("form");
            form.method = "dialog";
            var buttons = el("div", "", "ai-policies__row");
            var no = el("button", "Cancel", "ai-policies__button ai-policies__button--plain");
            var yes = el("button", "Yes, do it", "ai-policies__button");
            no.value = "";
            yes.value = "yes";
            buttons.append(no, yes);
            form.append(el("p", question), buttons);
            box.appendChild(form);
            box.addEventListener("close", function () {
                box.remove();
                resolve(box.returnValue === "yes");
            });
            document.body.appendChild(box);
            box.showModal();
        });
    }

    function act(method, d, path, question, done) {
        (question ? ask(question) : Promise.resolve(true)).then(function (yes) {
            if (!yes) {
                return;
            }
            call(method, d.id + path)
                .then(function () {
                    say(done);
                })
                .catch(function (error) {
                    say(error.message);
                })
                .finally(load);
        });
    }

    function row(d) {
        var name = d.title || d.file_name;
        var tr = el("tr");
        var first = el("td");
        first.appendChild(el("strong", name));
        first.appendChild(el("div", d.title ? d.doc_key + " · " + d.file_name : "", "ai-policies__hint"));
        tr.appendChild(first);
        tr.appendChild(el("td", d.version || ""));
        var status = el("td", statusText(d));
        status.dataset.status = d.status;
        tr.appendChild(status);
        tr.appendChild(el("td", dates(d)));
        tr.appendChild(el("td", audience(d)));
        var actions = el("td", "", "ai-policies__row");
        if (d.status === "ready" || d.status === "withdrawn") {
            actions.appendChild(
                action("Review and publish", name, function () {
                    review(d);
                })
            );
        }
        if (d.status !== "processing") {
            actions.appendChild(
                action("Reindex", name, function () {
                    act("POST", d, "/reindex/", null, "Reindexing " + name + ".");
                })
            );
        }
        if (info.can_withdraw && (d.status === "published" || d.status === "superseded")) {
            actions.appendChild(
                action("Withdraw", name, function () {
                    act(
                        "POST", d, "/withdraw/",
                        "Withdraw “" + name + "”? The assistant stops using it at once.",
                        name + " is withdrawn."
                    );
                })
            );
        }
        if (info.can_delete) {
            actions.appendChild(
                action("Delete", name, function () {
                    act(
                        "DELETE", d, "/",
                        "Delete “" + name + "” for good? The file can't be recovered.",
                        name + " is deleted."
                    );
                })
            );
        }
        tr.appendChild(actions);
        return tr;
    }

    function load() {
        clearTimeout(timer);
        return call("GET", "")
            .then(function (data) {
                info = data;
                body.textContent = "";
                data.documents.forEach(function (d) {
                    body.appendChild(row(d));
                });
                if (!data.documents.length) {
                    var empty = el("td", "No documents yet.");
                    empty.colSpan = 6;
                    body.appendChild(el("tr")).appendChild(empty);
                }
                var busy = data.documents.some(function (d) {
                    return d.status === "processing" || d.reindex;
                });
                if (busy) {
                    timer = setTimeout(load, 2000);
                }
            })
            .catch(function (error) {
                say(error.message);
            });
    }

    // ---- upload --------------------------------------------------------------------------

    function upload(file) {
        if (!file) {
            return;
        }
        if (file.size > 10 * 1024 * 1024) {
            say("Please choose a file of at most 10 MB.");
            return;
        }
        say("Uploading " + file.name + "...");
        var data = new FormData();
        data.append("file", file);
        call("POST", "", { body: data })
            .then(function (result) {
                say(
                    result.already_uploaded
                        ? "This exact file was already uploaded; nothing changed."
                        : file.name + " is uploaded and being processed."
                );
            })
            .catch(function (error) {
                say(error.message);
            })
            .finally(function () {
                fileInput.value = "";
                load();
            });
    }

    root.querySelector(".ai-policies__choose").addEventListener("click", function () {
        fileInput.click();
    });
    fileInput.addEventListener("change", function () {
        upload(fileInput.files[0]);
    });
    ["dragenter", "dragover"].forEach(function (name) {
        drop.addEventListener(name, function (event) {
            event.preventDefault();
            drop.classList.add("ai-policies__drop--over");
        });
    });
    ["dragleave", "drop"].forEach(function (name) {
        drop.addEventListener(name, function (event) {
            event.preventDefault();
            drop.classList.remove("ai-policies__drop--over");
        });
    });
    drop.addEventListener("drop", function (event) {
        if (event.dataTransfer.files.length > 1) {
            say("One document at a time, please.");
            return;
        }
        upload(event.dataTransfer.files[0]);
    });

    // ---- review and publish ----------------------------------------------------------------

    // "All" and the single choices exclude each other; nothing ticked is not accepted.
    function choices(selector, all, options, chosen) {
        var set = dialog.querySelector(selector);
        set.querySelectorAll("label").forEach(function (node) {
            node.remove();
        });
        [all].concat(options).forEach(function (name, i) {
            var label = el("label");
            var box = el("input");
            box.type = "checkbox";
            box.value = i ? name : "";
            box.checked = chosen === "all" ? !i : chosen.indexOf(name) >= 0;
            box.addEventListener("change", function () {
                set.querySelectorAll("input").forEach(function (other) {
                    if (box.checked && other !== box && (!i || !other.value)) {
                        other.checked = false;
                    }
                });
            });
            label.appendChild(box);
            label.appendChild(document.createTextNode(" " + name));
            set.appendChild(label);
        });
    }

    function chosen(selector) {
        return Array.prototype.map.call(
            dialog.querySelectorAll(selector + " input:checked"),
            function (box) {
                return box.value;
            }
        );
    }

    function review(d) {
        call("GET", d.id + "/")
            .then(function (full) {
                var s = full.suggested || {};
                var known = !!full.effective_from; // published before: start from what was confirmed
                reviewing = full;
                formError.textContent = "";
                form.reset();
                form.doc_key.value = full.doc_key || s.doc_key || "";
                form.elements.title.value = full.title || s.title || "";
                form.version.value = full.version || s.version || "";
                form.effective_from.value = full.effective_from || s.effective_from || "";
                form.effective_to.value = full.effective_to || "";
                form.company.value = info.company.name;
                var offices = known ? (full.offices.length ? full.offices : "all") : s.offices || [];
                choices(".ai-policies__offices", "All offices", info.offices, offices);
                choices(
                    ".ai-policies__contracts", "All contract types", info.contract_types,
                    known && full.contract_types.length ? full.contract_types : "all"
                );
                var warnings = dialog.querySelector(".ai-policies__warnings");
                warnings.textContent = "";
                full.warnings.forEach(function (w) {
                    warnings.appendChild(el("li", w));
                });
                var sections = dialog.querySelector(".ai-policies__sections");
                sections.textContent = "";
                full.sections.forEach(function (c) {
                    var where = c.offices.length ? " (" + c.offices.join(", ") + " only)" : "";
                    sections.appendChild(el("li", (c.section || "") + " " + c.title + where));
                });
                dialog.showModal();
            })
            .catch(function (error) {
                say(error.message);
            });
    }

    form.addEventListener("submit", function (event) {
        event.preventDefault();
        var offices = chosen(".ai-policies__offices");
        var contracts = chosen(".ai-policies__contracts");
        var who = form.querySelector("input[name=audience]:checked");
        if (
            !form.doc_key.value.trim() || !form.elements.title.value.trim() ||
            !form.version.value.trim() || !form.effective_from.value ||
            !offices.length || !contracts.length || !who
        ) {
            formError.textContent =
                "Please fill in every field, and choose offices, contract types and readers.";
            return;
        }
        call("POST", reviewing.id + "/publish/", {
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                doc_key: form.doc_key.value.trim(),
                title: form.elements.title.value.trim(),
                version: form.version.value.trim(),
                effective_from: form.effective_from.value,
                effective_to: form.effective_to.value || null,
                company_id: info.company.id,
                offices: offices.filter(Boolean),
                contract_types: contracts.filter(Boolean),
                audience: who.value,
            }),
        })
            .then(function () {
                dialog.close();
                say(form.elements.title.value + " is published.");
                load();
            })
            .catch(function (error) {
                formError.textContent = error.message;
            });
    });
    dialog.querySelector(".ai-policies__cancel").addEventListener("click", function () {
        dialog.close();
    });

    load();
})();
