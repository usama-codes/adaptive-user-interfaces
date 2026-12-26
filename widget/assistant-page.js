//-- copyright
// Adaptive UI for OpenProject
// Copyright (C) 2026 the Adaptive UI Team
//
// This program is free software; you can redistribute it and/or modify it under
// the terms of the GNU General Public License version 3. See LICENSE and NOTICE.md.
//++

// The Assistant page (T7.11): every conversation the user had with the assistant,
// kept by the service, with room for the conversation and its changes.
(function (root) {
  "use strict";

  const DAY_MS = 24 * 60 * 60 * 1000;
  const PERSONAL_PAGES = new Set(["my_page", "time_tracking"]);
  const MAX_TEXT = 2000;

  function capitalized(text) {
    return text ? text[0].toUpperCase() + text.slice(1) : text;
  }

  function words(identifier) {
    return String(identifier ?? "").replace(/_/g, " ");
  }

  function describeChange(payload) {
    if (!payload || typeof payload !== "object") return [];
    if (payload.action === "composite") {
      return (Array.isArray(payload.value) ? payload.value : []).flatMap(describeChange);
    }
    if (payload.action === "set_column_visibility") {
      return [`${payload.value === false ? "Hide" : "Show"} the ${words(payload.target)} column`];
    }
    const action = capitalized(words(payload.action || "change"));
    return [payload.target ? `${action}: ${words(payload.target)}` : action];
  }

  function groupOf(updatedAt, now) {
    const updated = new Date(updatedAt);
    const today = new Date(now);
    if (updated.toDateString() === today.toDateString()) return "Today";
    return now - updated.getTime() < 7 * DAY_MS ? "This week" : "Older";
  }

  function mount(page, env) {
    const { document, fetch } = env;
    const now = env.now ?? (() => Date.now());
    const confirm = env.confirm ?? (() => true);
    const slots = env.slots ?? null;
    const base = String(page.dataset.bffBaseUrl || "").replace(/\/+$/, "");
    const userAssertion = page.dataset.userAssertion || "";

    const listBody = page.querySelector(".aiw-assistant__list-body");
    const view = page.querySelector(".aiw-assistant__conversation");
    const activeBody = page.querySelector(".aiw-assistant__active-body");

    const sessions = new Map();
    const projectNames = new Map();
    let conversations = [];
    let open = null;

    function element(tag, className, text) {
      const node = document.createElement(tag);
      if (className) node.className = className;
      if (text !== undefined) node.textContent = text;
      return node;
    }

    function button(className, text, onClick) {
      const node = element("button", `Button Button--small ${className}`, text);
      node.type = "button";
      node.addEventListener("click", onClick);
      return node;
    }

    function note(text, className = "aiw-assistant__note") {
      return element("p", className, text);
    }

    async function createSession(projectId) {
      const body = { user_assertion: userAssertion };
      if (projectId) body.project_id = projectId;
      const response = await fetch(`${base}/session`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!response.ok) throw new Error("SESSION_UNAVAILABLE");
      return (await response.json()).session_id;
    }

    function sessionFor(projectId) {
      const key = projectId ?? "none";
      if (!sessions.has(key)) {
        const pending = createSession(projectId);
        pending.catch(() => sessions.delete(key));
        sessions.set(key, pending);
      }
      return sessions.get(key);
    }

    // Each request names the session; one that expired is replaced once.
    async function call(method, path, { body, query = "", projectId = null } = {}) {
      const send = async () => {
        const sessionId = await sessionFor(projectId);
        const withSession = `session_id=${encodeURIComponent(sessionId)}`;
        if (body === undefined) {
          return fetch(`${base}${path}?${withSession}${query}`, { method });
        }
        return fetch(`${base}${path}`, {
          method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ session_id: sessionId, ...body }),
        });
      };
      let response = await send();
      if (response.status === 401) {
        sessions.delete(projectId ?? "none");
        response = await send();
      }
      return response;
    }

    async function json(method, path, options) {
      const response = await call(method, path, options);
      if (!response.ok) throw new Error(`REQUEST_FAILED_${response.status}`);
      return response.status === 204 ? null : response.json();
    }

    function pagesOf(conversation) {
      return [...(slots?.pagesAt?.(conversation.page_path) ?? [])];
    }

    function pageLabel(conversation) {
      const name = pagesOf(conversation).map((page) => slots?.PAGE_NAMES?.[page]).find(Boolean);
      return name ? capitalized(name) : conversation.page_path;
    }

    async function projectName(projectId) {
      if (!projectId) return "No project";
      if (!projectNames.has(projectId)) {
        projectNames.set(
          projectId,
          fetch(`/api/v3/projects/${projectId}`, { headers: { Accept: "application/hal+json" } })
            .then((response) => (response.ok ? response.json() : null))
            .then((project) => project?.name || `Project ${projectId}`)
            .catch(() => `Project ${projectId}`)
        );
      }
      return projectNames.get(projectId);
    }

    function placeOf(conversation) {
      const line = element("span", "aiw-assistant__place", pageLabel(conversation));
      projectName(conversation.project_id).then((name) => {
        line.textContent = `${name} · ${pageLabel(conversation)}`;
      });
      return line;
    }

    function titleOf(conversation) {
      return conversation.title || "Untitled conversation";
    }

    function renderList() {
      listBody.replaceChildren();
      if (conversations.length === 0) {
        listBody.append(
          note("No conversations yet. Ask the assistant on any page and the conversation shows here.")
        );
        return;
      }

      const groups = new Map([["Today", []], ["This week", []], ["Older", []]]);
      conversations.forEach((item) => groups.get(groupOf(item.updated_at, now())).push(item));

      for (const [name, items] of groups) {
        if (items.length === 0) continue;
        const list = element("ul", "aiw-assistant__items");
        for (const item of items) {
          const entry = element("li", "aiw-assistant__item");
          const link = button("aiw-assistant__open", titleOf(item), () => openConversation(item.conversation_id));
          link.className = "aiw-assistant__open";
          if (open?.conversation_id === item.conversation_id) link.setAttribute("aria-current", "true");
          entry.append(link, placeOf(item));
          list.append(entry);
        }
        listBody.append(element("h3", "aiw-assistant__group", name), list);
      }

      listBody.append(
        button("Button--danger aiw-assistant__delete-all", "Delete all conversations", deleteAll)
      );
    }

    function showFailure(text, retry) {
      listBody.replaceChildren(note(text, "aiw-assistant__error"), button("aiw-assistant__retry", "Try again", retry));
    }

    async function loadList() {
      if (!userAssertion) {
        listBody.replaceChildren(
          note("The assistant can't tell who you are here, so no conversations are kept.")
        );
        return;
      }
      try {
        conversations = (await json("GET", "/conversations"))?.conversations ?? [];
      } catch {
        showFailure("Your conversations couldn't be loaded. The assistant service may be unavailable.", start);
        return false;
      }
      renderList();
      return true;
    }

    function messageNode(message) {
      const node = element("div", `aiw-assistant__message aiw-assistant__message--${message.sender}`);
      node.append(element("p", "aiw-assistant__text", message.text));
      if (message.change?.name) {
        const card = element("div", "aiw-assistant__change");
        card.append(element("span", "aiw-assistant__change-label", "Applied"), element("span", "", message.change.name));
        if (message.change.version_id) {
          card.append(element("span", "aiw-assistant__change-version", `version ${message.change.version_id.slice(0, 8)}`));
        }
        node.append(card);
      }
      return node;
    }

    function renderConversation(conversation) {
      view.replaceChildren();
      if (!conversation) {
        view.append(note("Choose a conversation to read it."));
        activeBody.replaceChildren();
        return;
      }

      const header = element("header", "aiw-assistant__header");
      const title = element("h2", "aiw-assistant__title", titleOf(conversation));
      const goTo = element("a", "Button Button--small aiw-assistant__go", "Go to page");
      goTo.href = conversation.page_path;
      const actions = element("div", "aiw-assistant__actions");
      actions.append(
        goTo,
        button("aiw-assistant__rename", "Rename", () => startRename(conversation, header, title)),
        button("Button--danger aiw-assistant__delete", "Delete", () => deleteConversation(conversation))
      );
      header.append(title, placeOf(conversation), actions);

      const messages = element("div", "aiw-assistant__messages");
      messages.setAttribute("role", "log");
      messages.setAttribute("aria-live", "polite");
      conversation.messages.forEach((message) => messages.append(messageNode(message)));

      view.append(header, messages, composer(conversation, messages));
      loadActiveChanges(conversation);
    }

    function startRename(conversation, header, title) {
      const form = element("form", "aiw-assistant__rename-form");
      const input = element("input", "form--text-field aiw-assistant__rename-input");
      input.value = titleOf(conversation);
      input.maxLength = 120;
      input.setAttribute("aria-label", "Conversation title");
      const save = element("button", "Button Button--small Button--primary aiw-assistant__rename-save", "Save");
      save.type = "submit";
      const cancel = button("aiw-assistant__rename-cancel", "Cancel", () => form.replaceWith(title));
      form.append(input, save, cancel);
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const wanted = input.value.trim();
        if (!wanted) return;
        try {
          await json("PATCH", `/conversations/${encodeURIComponent(conversation.conversation_id)}`, {
            body: { title: wanted },
          });
        } catch {
          form.append(note("The title couldn't be saved. Please try again.", "aiw-assistant__error"));
          return;
        }
        conversation.title = wanted;
        title.textContent = wanted;
        form.replaceWith(title);
        await loadList();
      });
      title.replaceWith(form);
      input.focus();
    }

    async function deleteConversation(conversation) {
      if (!confirm(`Delete "${titleOf(conversation)}"? Its messages are deleted too.`)) return;
      try {
        await json("DELETE", `/conversations/${encodeURIComponent(conversation.conversation_id)}`);
      } catch {
        view.append(note("The conversation couldn't be deleted. Please try again.", "aiw-assistant__error"));
        return;
      }
      open = null;
      renderConversation(null);
      await loadList();
    }

    async function deleteAll() {
      if (!confirm("Delete all your conversations? Their messages are deleted too.")) return;
      try {
        await json("DELETE", "/conversations");
      } catch {
        listBody.append(note("Your conversations couldn't be deleted. Please try again.", "aiw-assistant__error"));
        return;
      }
      open = null;
      renderConversation(null);
      await loadList();
    }

    function intentPage(conversation) {
      return pagesOf(conversation).find((page) => slots?.PAGE_NAMES?.[page]) ?? null;
    }

    function replyTo(result, conversation) {
      if (result?.status === "ok" && typeof result.capability?.name === "string") {
        const name = result.capability.name;
        if (!result.ui_change) return { text: `${name}: ${result.capability.description ?? ""}`.trim() };
        return {
          text: `Done: ${name}. It shows on the ${pageLabel(conversation).toLowerCase()} when you open it.`,
          change: { name: name.slice(0, 200), version_id: result.version_id ?? null },
        };
      }
      if (result?.status === "proposed") {
        return {
          text: "I made a new component for that. Open the page to preview it and add it there.",
        };
      }
      if (result?.status === "fallback" || result?.status === "rejected") {
        const fallback =
          result.status === "fallback"
            ? "I couldn't understand that request. Try rephrasing."
            : "You do not have permission to perform this action.";
        return { text: typeof result.message === "string" && result.message.trim() ? result.message : fallback };
      }
      return { text: "I couldn't process that request. Please try again." };
    }

    async function keep(conversation, message) {
      try {
        await json("POST", `/conversations/${encodeURIComponent(conversation.conversation_id)}/messages`, {
          body: message,
        });
      } catch {
        return false;
      }
      return true;
    }

    function composer(conversation, messages) {
      const form = element("form", "aiw-assistant__composer");
      const input = element("textarea", "form--text-area aiw-assistant__input");
      input.rows = 2;
      input.maxLength = MAX_TEXT;
      input.placeholder = "Continue this conversation…";
      input.setAttribute("aria-label", "Your message");
      const send = element("button", "Button Button--primary aiw-assistant__send", "Send");
      send.type = "submit";
      const status = element("p", "aiw-assistant__status");
      status.setAttribute("role", "status");
      form.append(input, send, status);

      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const text = input.value.trim();
        if (!text || send.disabled) return;

        send.disabled = true;
        status.textContent = "Working on it…";
        const asked = { sender: "user", text };
        messages.append(messageNode(asked));
        input.value = "";
        const kept = await keep(conversation, asked);

        let reply;
        try {
          const page = intentPage(conversation);
          const result = await json("POST", "/intent", {
            projectId: conversation.project_id,
            body: { raw_text: text, ...(page ? { page } : {}) },
          });
          reply = { sender: "assistant", ...replyTo(result, conversation) };
        } catch {
          reply = { sender: "assistant", text: "I couldn't reach the assistant service. Please try again." };
        }

        messages.append(messageNode(reply));
        if (kept) await keep(conversation, reply);
        status.textContent = kept ? "" : "This message couldn't be saved to the conversation.";
        send.disabled = false;
        loadActiveChanges(conversation);
        await loadList();
      });
      return form;
    }

    async function loadActiveChanges(conversation) {
      const personal = pagesOf(conversation).find((page) => PERSONAL_PAGES.has(page));
      if (!conversation.project_id && !personal) {
        activeBody.replaceChildren(note("Changes are kept per project; this page has none."));
        return;
      }

      let active;
      try {
        const query = personal ? `&page=${personal}` : `&project_id=${conversation.project_id}`;
        active = await json("GET", "/diffs/active", { query });
      } catch {
        activeBody.replaceChildren(note("The changes on this page couldn't be loaded.", "aiw-assistant__error"));
        return;
      }
      if (open?.conversation_id !== conversation.conversation_id) return;

      const names = [
        ...(active?.diffs ?? []).flatMap((diff) => describeChange(diff.payload)),
        ...(active?.components ?? []).map((spec) => `Component: ${spec?.title || spec?.id || "untitled"}`),
      ];
      if (names.length === 0) {
        activeBody.replaceChildren(note("No changes are active on this page."));
        return;
      }
      const list = element("ul", "aiw-assistant__active-list");
      names.forEach((name) => list.append(element("li", "", name)));
      activeBody.replaceChildren(list);
    }

    async function openConversation(conversationId) {
      let conversation;
      try {
        conversation = await json("GET", `/conversations/${encodeURIComponent(conversationId)}`);
      } catch {
        view.replaceChildren(note("This conversation couldn't be loaded.", "aiw-assistant__error"));
        return;
      }
      open = conversation;
      renderList();
      renderConversation(conversation);
    }

    async function start() {
      listBody.replaceChildren(note("Loading your conversations…"));
      renderConversation(null);
      if (!(await loadList())) return;
      const wanted = new URLSearchParams(env.search ?? "").get("conversation");
      const first = conversations.find((item) => item.conversation_id === wanted) ?? conversations[0];
      if (first) await openConversation(first.conversation_id);
    }

    const ready = start();
    return { ready, reload: start };
  }

  const api = { mount, describeChange, groupOf };
  root.AdaptiveAssistantPage = api;

  function mountOnPage() {
    const page = root.document.getElementById("aiw-assistant-page");
    if (!page) return;
    mount(page, {
      document: root.document,
      fetch: root.fetch.bind(root),
      confirm: root.confirm.bind(root),
      slots: root.AdaptiveComponentSlots,
      search: root.location?.search,
    });
  }

  // After every deferred script, so the slots module (page names) is there.
  if (root.document?.addEventListener) {
    if (root.document.readyState === "loading") {
      root.document.addEventListener("DOMContentLoaded", mountOnPage);
    } else {
      mountOnPage();
    }
  }

  if (typeof module === "object" && module.exports) {
    module.exports = api;
  }
})(typeof globalThis !== "undefined" ? globalThis : this);
