(function () {
  "use strict";

  function initializeWidget() {
    const root = document.getElementById("adaptive-intent-widget-root");

    if (!root || root.dataset.initialized === "true") {
      return;
    }

    root.dataset.initialized = "true";

    // The BFF URL is configurable through ADAPTIVE_UI_BFF_URL.
    const bffBaseUrl = (root.dataset.bffBaseUrl || "").replace(/\/+$/, "");

    // Keep the session ID in memory only. T2.8 will use it for /intent.
    let sessionId = null;

    async function initializeSession() {
      if (!bffBaseUrl) {
        console.error("Adaptive Assistant: BFF URL is not configured.");
        return;
      }

      try {
        const response = await fetch(`${bffBaseUrl}/session`, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
        });

        if (!response.ok) {
          throw new Error(`Session request failed with HTTP ${response.status}`);
        }

        const data = await response.json();

        if (!data.session_id) {
          throw new Error("Session response did not contain a session_id.");
        }

        sessionId = data.session_id;
      } catch (error) {
        console.error("Adaptive Assistant: session initialization failed.", error);
      }
    }

    initializeSession();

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

      // Use textContent to prevent user input from being interpreted as HTML.
      message.textContent = text;
      messages.appendChild(message);
      messages.scrollTop = messages.scrollHeight;
    }

    launcher.addEventListener("click", function () {
      setPanelOpen(true);
    });

    closeButton.addEventListener("click", function () {
      setPanelOpen(false);
    });

    form.addEventListener("submit", function (event) {
      event.preventDefault();

      const message = input.value.trim();

      if (!message) {
        return;
      }

      appendMessage(message, "user");
      input.value = "";
      input.focus();
    });

  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initializeWidget);
  } else {
    initializeWidget();
  }
})();
