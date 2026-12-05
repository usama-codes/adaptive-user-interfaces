(function () {
  "use strict";

  function initializeWidget() {
    const root = document.getElementById("adaptive-intent-widget-root");

    if (!root || root.dataset.initialized === "true") {
      return;
    }

    root.dataset.initialized = "true";

    const bffBaseUrl = (root.dataset.bffBaseUrl || "").replace(/\/+$/, "");
    const projectId = Number.parseInt(root.dataset.projectId || "", 10);
    const hasProject = Number.isInteger(projectId) && projectId > 0;

    function postJson(path, body) {
      const options = {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
      };

      if (body !== undefined) {
        options.body = JSON.stringify(body);
      }

      return fetch(`${bffBaseUrl}${path}`, options);
    }

    function getJson(path) {
      return fetch(`${bffBaseUrl}${path}`, { method: "GET" });
    }

    async function createSession() {
      if (!bffBaseUrl) {
        throw new Error("BFF_NOT_CONFIGURED");
      }

      const response = await postJson(
        "/session",
        hasProject ? { project_id: projectId } : undefined
      );

      if (!response.ok) {
        throw new Error("SESSION_INITIALIZATION_FAILED");
      }

      const data = await response.json();

      if (!data || typeof data.session_id !== "string" || !data.session_id) {
        throw new Error("INVALID_SESSION_RESPONSE");
      }

      return data.session_id;
    }

    let sessionPromise = null;

    function startSession() {
      sessionPromise = createSession();
      // Avoid an unhandled rejection if initialization fails before submission.
      sessionPromise.catch(function () {});
    }

    startSession();

    async function getSession() {
      if (!sessionPromise) {
        startSession();
      }

      try {
        return await sessionPromise;
      } catch (error) {
        sessionPromise = null;
        throw error;
      }
    }

    const launcher = document.createElement("button");
    launcher.type = "button";
    launcher.className = "aiw-launcher";
    launcher.textContent = "Chat";
    launcher.setAttribute("aria-label", "Open adaptive assistant");
    launcher.setAttribute("aria-expanded", "false");

    const panel = document.createElement("section");
    panel.className = "aiw-panel";
    panel.hidden = true;
    panel.setAttribute("aria-label", "Adaptive assistant");

    const header = document.createElement("header");
    header.className = "aiw-header";

    const heading = document.createElement("h2");
    heading.textContent = "Adaptive Assistant";

    const closeButton = document.createElement("button");
    closeButton.type = "button";
    closeButton.className = "aiw-close";
    closeButton.textContent = "×";
    closeButton.setAttribute("aria-label", "Close assistant");

    const undoButton = document.createElement("button");
    undoButton.type = "button";
    undoButton.className = "aiw-undo";
    undoButton.textContent = "Undo";
    undoButton.setAttribute("aria-label", "Undo the last change");
    // Changes are stored per project, so undo is only offered on project pages.
    undoButton.hidden = !hasProject;

    const headerActions = document.createElement("div");
    headerActions.className = "aiw-header-actions";
    headerActions.append(undoButton, closeButton);

    header.append(heading, headerActions);

    const messages = document.createElement("div");
    messages.className = "aiw-messages";
    messages.setAttribute("role", "log");
    messages.setAttribute("aria-live", "polite");

    const welcomeMessage = document.createElement("p");
    welcomeMessage.className = "aiw-message aiw-assistant-message";
    welcomeMessage.textContent =
      "Hello! I'm your OpenProject assistant. How can I help?";

    messages.appendChild(welcomeMessage);

    const form = document.createElement("form");
    form.className = "aiw-form";

    const input = document.createElement("input");
    input.type = "text";
    input.className = "aiw-input";
    input.placeholder = "Type your message...";
    input.autocomplete = "off";
    input.setAttribute("aria-label", "Your message");
    input.required = true;

    const sendButton = document.createElement("button");
    sendButton.type = "submit";
    sendButton.className = "aiw-send";
    sendButton.textContent = "Send";

    form.append(input, sendButton);
    panel.append(header, messages, form);
    root.append(launcher, panel);

    function setPanelOpen(isOpen) {
      panel.hidden = !isOpen;
      launcher.setAttribute("aria-expanded", String(isOpen));

      if (isOpen) {
        input.focus();
      } else {
        launcher.focus();
      }
    }

    function setBusy(isBusy) {
      input.disabled = isBusy;
      sendButton.disabled = isBusy;
      undoButton.disabled = isBusy;

      if (isBusy) {
        form.setAttribute("aria-busy", "true");
      } else {
        form.removeAttribute("aria-busy");
      }
    }

    function appendMessage(text, sender) {
      const message = document.createElement("p");
      message.className =
        sender === "user"
          ? "aiw-message aiw-user-message"
          : "aiw-message aiw-assistant-message";

      message.textContent = text;
      messages.appendChild(message);
      messages.scrollTop = messages.scrollHeight;
    }

    // Sends a request with the current session. If the session expired, a new
    // one is created and the request is sent once more.
    async function sendWithSession(send) {
      let response = await send(await getSession());

      if (response.status === 401) {
        let errorBody = null;

        try {
          errorBody = await response.json();
        } catch {
          // An unreadable error response is handled as a normal request failure.
        }

        if (errorBody?.error?.code !== "SESSION_NOT_FOUND") {
          throw new Error("AUTHENTICATION_FAILED");
        }

        sessionPromise = null;
        response = await send(await getSession());
      }

      if (response.status === 401) {
        throw new Error("AUTHENTICATION_FAILED");
      }

      return response;
    }

    async function submitIntent(rawText) {
      const response = await sendWithSession(function (sessionId) {
        return postJson("/intent", {
          session_id: sessionId,
          raw_text: rawText,
        });
      });

      if (!response.ok) {
        throw new Error("INTENT_REQUEST_FAILED");
      }

      return response.json();
    }

    async function undoLastChange() {
      const activeResponse = await sendWithSession(function (sessionId) {
        return getJson(
          `/diffs/active?session_id=${encodeURIComponent(sessionId)}`
        );
      });

      if (!activeResponse.ok) {
        throw new Error("UNDO_FAILED");
      }

      const active = await activeResponse.json();

      if (!active || !active.version_id) {
        return { status: "nothing" };
      }

      const rollbackResponse = await sendWithSession(function (sessionId) {
        return postJson(
          `/diffs/${encodeURIComponent(active.version_id)}/rollback`,
          { session_id: sessionId }
        );
      });

      if (rollbackResponse.status === 409) {
        return { status: "conflict" };
      }

      if (!rollbackResponse.ok) {
        throw new Error("UNDO_FAILED");
      }

      return { status: "undone", ...(await rollbackResponse.json()) };
    }

    // Lets the code that applies UI changes (T3.7) re-apply the active version.
    function announceStateChange(versionId) {
      if (
        typeof root.dispatchEvent === "function" &&
        typeof CustomEvent === "function"
      ) {
        root.dispatchEvent(
          new CustomEvent("aiw:state-changed", {
            detail: { versionId: versionId },
          })
        );
      }
    }

    function displayUndoResult(result) {
      if (result.status === "nothing") {
        appendMessage("There's nothing to undo.", "assistant");
        return;
      }

      if (result.status === "conflict") {
        appendMessage(
          "Another change was saved at the same time. Please try undo again.",
          "assistant"
        );
        return;
      }

      announceStateChange(result.version_id);
      appendMessage(
        result.version_id
          ? "Undid the last change."
          : "Undid the last change. Your view is back to the default.",
        "assistant"
      );
    }

    function displayIntentResult(data) {
      if (!data || typeof data.status !== "string") {
        appendMessage(
          "I couldn't interpret the assistant's response. Please try again.",
          "assistant"
        );
        return;
      }

      if (data.status === "ok") {
        const capability = data.capability;

        if (
          !capability ||
          typeof capability.name !== "string" ||
          typeof capability.description !== "string"
        ) {
          appendMessage(
            "I couldn't retrieve the details for that request. Please try again.",
            "assistant"
          );
          return;
        }

        appendMessage(
          `${capability.name}\n${capability.description}`,
          "assistant"
        );
        return;
      }

      if (data.status === "fallback" || data.status === "rejected") {
        const message =
          typeof data.message === "string" && data.message.trim()
            ? data.message
            : data.status === "fallback"
              ? "I couldn't understand that request. Try rephrasing."
              : "You do not have permission to perform this action.";

        appendMessage(message, "assistant");
        return;
      }

      appendMessage(
        "I couldn't process that request. Please try again.",
        "assistant"
      );
    }

    function getUserFriendlyError(error) {
      if (error && error.message === "BFF_NOT_CONFIGURED") {
        return "The assistant is not configured yet. Please contact your administrator.";
      }

      if (
        error &&
        (error.message === "SESSION_INITIALIZATION_FAILED" ||
          error.message === "INVALID_SESSION_RESPONSE")
      ) {
        return "I couldn't start an assistant session. Please try again.";
      }

      if (error && error.message === "UNDO_FAILED") {
        return "I couldn't undo the last change. Please try again.";
      }

      if (error && error.message === "AUTHENTICATION_FAILED") {
        return "Your assistant session could not be authenticated. Please refresh the page and try again.";
      }

      return "I couldn't reach the assistant or process your request. Please check your connection and try again.";
    }

    launcher.addEventListener("click", function () {
      setPanelOpen(true);
    });

    closeButton.addEventListener("click", function () {
      setPanelOpen(false);
    });

    form.addEventListener("submit", async function (event) {
      event.preventDefault();

      const message = input.value.trim();

      if (!message || sendButton.disabled) {
        return;
      }

      appendMessage(message, "user");
      input.value = "";
      setBusy(true);
      sendButton.textContent = "Sending…";

      try {
        const result = await submitIntent(message);
        displayIntentResult(result);
      } catch (error) {
        appendMessage(getUserFriendlyError(error), "assistant");
        input.value = message;
      } finally {
        setBusy(false);
        sendButton.textContent = "Send";
        input.focus();
      }
    });

    undoButton.addEventListener("click", async function () {
      if (undoButton.disabled) {
        return;
      }

      setBusy(true);

      try {
        displayUndoResult(await undoLastChange());
      } catch (error) {
        appendMessage(getUserFriendlyError(error), "assistant");
      } finally {
        setBusy(false);
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initializeWidget);
  } else {
    initializeWidget();
  }
})();
