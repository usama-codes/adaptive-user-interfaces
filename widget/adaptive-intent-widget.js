(function () {
  "use strict";

  function initializeWidget() {
    const root = document.getElementById("adaptive-intent-widget-root");

    if (!root || root.dataset.initialized === "true") {
      return;
    }

    root.dataset.initialized = "true";

    const bffBaseUrl = (root.dataset.bffBaseUrl || "").replace(/\/+$/, "");

    async function createSession() {
      if (!bffBaseUrl) {
        throw new Error("BFF_NOT_CONFIGURED");
      }

      const response = await fetch(`${bffBaseUrl}/session`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
      });

      if (!response.ok) {
        throw new Error("SESSION_INITIALIZATION_FAILED");
      }

      const data = await response.json();

      if (!data || typeof data.session_id !== "string" || !data.session_id) {
        throw new Error("INVALID_SESSION_RESPONSE");
      }

      return data.session_id;
    }

    let sessionPromise = createSession();

    // Avoid an unhandled rejection if initialization fails before submission.
    sessionPromise.catch(function () {});

    async function getSession() {
      if (!sessionPromise) {
        sessionPromise = createSession();
        sessionPromise.catch(function () {});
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

    header.append(heading, closeButton);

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

    async function submitIntent(rawText) {
      let sessionId = await getSession();

      let response = await fetch(`${bffBaseUrl}/intent`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify({
          session_id: sessionId,
          raw_text: rawText,
        }),
      });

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
        sessionId = await getSession();

        response = await fetch(`${bffBaseUrl}/intent`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            session_id: sessionId,
            raw_text: rawText,
          }),
        });
      }

      if (!response.ok) {
        if (response.status === 401) {
          throw new Error("AUTHENTICATION_FAILED");
        }

        throw new Error("INTENT_REQUEST_FAILED");
      }

      return response.json();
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
      input.disabled = true;
      sendButton.disabled = true;
      sendButton.textContent = "Sending…";
      form.setAttribute("aria-busy", "true");

      try {
        const result = await submitIntent(message);
        displayIntentResult(result);
      } catch (error) {
        appendMessage(getUserFriendlyError(error), "assistant");
        input.value = message;
      } finally {
        input.disabled = false;
        sendButton.disabled = false;
        sendButton.textContent = "Send";
        form.removeAttribute("aria-busy");
        input.focus();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initializeWidget);
  } else {
    initializeWidget();
  }
})();
