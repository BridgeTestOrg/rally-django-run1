// Live conditions (RDJ-4): fetch the server-rendered fragment once and swap it
// in. Any failure (network error, non-2xx, missing nodes, timeout) shows the
// <template> notice rendered in "/". No polling, no retries, no console output.
(function () {
  "use strict";

  // Over RDJ-3's 3 s weather budget, with margin for the request itself.
  var DEADLINE_MS = 5000;

  var section = document.querySelector("[data-live]");
  if (!section) {
    return;
  }
  var slot = section.querySelector("[data-live-stamp-slot]");
  var results = section.querySelector("[data-live-results]");
  var fallback = section.querySelector("template[data-live-fallback]");
  var url = section.getAttribute("data-live-url");
  if (!slot || !results || !url) {
    return;
  }

  function settle(stampNodes, resultNodes) {
    if (!section.isConnected) {
      return;
    }
    slot.replaceChildren.apply(slot, stampNodes);
    results.replaceChildren.apply(results, resultNodes);
    results.setAttribute("aria-busy", "false");
  }

  function showFallback() {
    var nodes = fallback ? [document.importNode(fallback.content, true)] : [];
    settle([], nodes);
  }

  function apply(html) {
    var doc = new DOMParser().parseFromString(html, "text/html");
    var stamp = doc.querySelector("[data-live-stamp]");
    var payload = doc.querySelector("[data-live-payload]");
    // Validate both nodes before touching either destination.
    if (!stamp || !payload || !payload.firstElementChild) {
      throw new Error("incomplete fragment");
    }
    var nodes = Array.prototype.map.call(payload.childNodes, function (node) {
      return document.importNode(node, true);
    });
    settle([document.importNode(stamp, true)], nodes);
  }

  // One deadline bounds both the request and the body read.
  var controller = new AbortController();
  var timer = setTimeout(function () {
    controller.abort();
  }, DEADLINE_MS);

  fetch(url, {
    credentials: "same-origin",
    headers: { Accept: "text/html" },
    signal: controller.signal,
  })
    .then(function (response) {
      if (!response.ok) {
        throw new Error("status " + response.status);
      }
      return response.text();
    })
    .then(apply)
    .catch(showFallback)
    .finally(function () {
      clearTimeout(timer);
    });
})();
