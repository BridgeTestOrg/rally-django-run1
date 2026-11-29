// Waitlist enhancement. Without it the form is a plain POST to "/" that the
// server answers with the whole page. With it, a submit shows "Joining…",
// ignores a second press while the request is in flight, posts the same form
// data in place and swaps only the waitlist card from the server's response.
// It never logs and never stores form data.
(function () {
  "use strict";

  var panel = document.getElementById("waitlist-panel");
  if (!panel || !window.fetch || !window.FormData || !window.DOMParser) {
    return; // The native form keeps working.
  }

  var CONTENT = "[data-waitlist-content]";
  var inFlight = false;

  function statusNode() {
    return panel.querySelector("[data-waitlist-status]");
  }

  function setPending(form, button, text) {
    button.disabled = true;
    button.classList.add("is-loading");
    button.setAttribute("aria-busy", "true");
    if (!button.querySelector(".spinner")) {
      var spinner = document.createElement("span");
      spinner.className = "spinner";
      spinner.setAttribute("aria-hidden", "true");
      button.insertBefore(spinner, button.firstChild);
    }
    var label = button.querySelector(".button__label");
    if (label) {
      label.textContent = text;
    }
    var status = statusNode();
    if (status) {
      status.textContent = text;
    }
  }

  function clearPending(button, labelText) {
    button.disabled = false;
    button.classList.remove("is-loading");
    button.removeAttribute("aria-busy");
    var spinner = button.querySelector(".spinner");
    if (spinner) {
      spinner.remove();
    }
    var label = button.querySelector(".button__label");
    if (label) {
      label.textContent = labelText;
    }
  }

  // Keep the current form, show the content-backed retry message, restore the
  // button. The POST is never replayed automatically.
  function showRetry(form, button, labelText) {
    clearPending(button, labelText);
    var retry = form.querySelector("[data-waitlist-retry]");
    var status = statusNode();
    if (retry) {
      retry.hidden = false;
    }
    if (status) {
      status.textContent = retry ? retry.textContent : "";
    }
  }

  function swap(current, incoming) {
    var focusInside = panel.contains(document.activeElement);
    var replacement = document.importNode(incoming, true);
    current.replaceWith(replacement);

    var status = statusNode();
    var state = replacement.getAttribute("data-state");
    var invalid = replacement.querySelector('[aria-invalid="true"]');
    var retry = replacement.querySelector("[data-waitlist-retry]:not([hidden])");
    if (status) {
      // A server-only error has no field to point at, so announce it.
      status.textContent = state === "error" && !invalid && retry ? retry.textContent : "";
    }
    if (!focusInside) {
      return; // Focus moved elsewhere on the page: leave it there.
    }
    var target = null;
    if (state === "error") {
      target = invalid;
    } else if (state === "joined" || state === "duplicate") {
      target = replacement.querySelector(".waitlist-result__title");
    }
    if (target) {
      target.focus();
    }
  }

  panel.addEventListener("submit", function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement) || !form.hasAttribute("data-waitlist-form")) {
      return;
    }
    if (inFlight) {
      event.preventDefault(); // A second press does nothing.
      return;
    }
    var button = form.querySelector('button[type="submit"]');
    var current = form.closest(CONTENT);
    if (!button || !current) {
      return; // Unrecognized markup: let the native POST happen.
    }
    event.preventDefault();
    inFlight = true;

    var data = new FormData(form);
    var label = button.querySelector(".button__label");
    var labelText = label ? label.textContent : "";
    setPending(form, button, form.getAttribute("data-submitting") || labelText);

    fetch("/", {
      method: "POST",
      body: data,
      credentials: "same-origin",
      headers: { Accept: "text/html" },
    })
      .then(
        function (response) {
          if (!response.ok) {
            throw new Error("bad response");
          }
          return response.text().then(function (html) {
            if (!current.isConnected) {
              return; // The card was replaced meanwhile: ignore this response.
            }
            var doc = new DOMParser().parseFromString(html, "text/html");
            var incoming = doc.querySelector("#waitlist-panel " + CONTENT);
            if (!incoming) {
              throw new Error("malformed response");
            }
            swap(current, incoming);
            inFlight = false;
          });
        },
        function () {
          // The network failed: fall back to the native post, bypassing this
          // listener. inFlight stays set while the page navigates.
          HTMLFormElement.prototype.submit.call(form);
          return null;
        }
      )
      .catch(function () {
        if (current.isConnected) {
          showRetry(form, button, labelText);
        }
        inFlight = false;
      });
  });
})();
