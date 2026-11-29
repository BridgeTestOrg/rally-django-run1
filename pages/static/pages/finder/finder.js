/*
 * Court finder: progressive updates for the server-rendered GET form.
 *
 * The URL is the only source of truth. On every change the form is
 * serialized into the query string (history.replaceState, so no history
 * entry), and the server-rendered results fragment at /finder/ is fetched and
 * swapped in place. The form, the summary and the live region are never
 * replaced, so focus stays on the changed control. A response is applied only
 * when it belongs to the latest request and its query still equals
 * location.search; when the latest request fails, the page navigates to the
 * same filter URL so the server renders the matching rows. It never logs.
 */
(function () {
  "use strict";

  var form = document.querySelector("[data-finder-form]");
  if (
    !form ||
    typeof window.fetch !== "function" ||
    typeof window.AbortController !== "function" ||
    typeof window.URLSearchParams !== "function" ||
    typeof window.FormData !== "function" ||
    !window.history ||
    typeof window.history.replaceState !== "function"
  ) {
    return;
  }

  var RADIOS = ["state", "day", "time"];
  var BOXES = ["lights", "parking"];
  // Gap between clearing and rewriting the count, so an unchanged count is
  // still announced by the polite live region.
  var COUNT_DELAY_MS = 100;

  var seq = 0; // the sequence number of the current (latest) request
  var controller = null; // aborts the current request
  var inflightSearch = null; // the search string the current request is for
  var countTimer = null; // the scheduled count write, if any
  var busyEl = null; // the element carrying aria-busy for the current request
  var renderIncomplete = false; // a count write was interrupted

  function resultsRoot() {
    return document.querySelector("[data-finder-results]");
  }

  function busyTarget(root) {
    return root.querySelector("[data-finder-list]") || root.querySelector("[data-finder-body]");
  }

  function clearBusy() {
    if (busyEl) {
      busyEl.removeAttribute("aria-busy");
      busyEl = null;
    }
  }

  function setBusy(el) {
    clearBusy();
    if (el) {
      el.setAttribute("aria-busy", "true");
      busyEl = el;
    }
  }

  // Invalidate the current request and anything it scheduled.
  function cancelPending() {
    seq += 1;
    if (controller) {
      controller.abort();
      controller = null;
    }
    inflightSearch = null;
    if (countTimer !== null) {
      window.clearTimeout(countTimer);
      countTimer = null;
      renderIncomplete = true;
    }
    clearBusy();
  }

  function owns(mine, search) {
    return mine === seq && search === window.location.search;
  }

  function finish(mine) {
    if (mine !== seq) {
      return;
    }
    controller = null;
    inflightSearch = null;
    clearBusy();
  }

  // Parse a fragment response; null unless it has every part we swap.
  function parseFragment(html) {
    var template = document.createElement("template");
    template.innerHTML = html;
    var root = template.content.querySelector("[data-finder-results]");
    if (!root) {
      return null;
    }
    var count = root.querySelector("[data-finder-count]");
    var body = root.querySelector("[data-finder-body]");
    var key = root.getAttribute("data-finder-key");
    if (!count || !body || key === null) {
      return null;
    }
    return { key: key, countText: count.textContent, body: body };
  }

  function fallback(search) {
    window.location.assign("/" + search);
  }

  function commit(mine, search, fragment) {
    var root = resultsRoot();
    var count = root && root.querySelector("[data-finder-count]");
    var body = root && root.querySelector("[data-finder-body]");
    if (!count || !body) {
      finish(mine);
      fallback(search);
      return;
    }
    count.textContent = "";
    countTimer = window.setTimeout(function () {
      countTimer = null;
      if (!owns(mine, search)) {
        finish(mine);
        return;
      }
      var nodes = Array.prototype.slice.call(fragment.body.childNodes);
      body.replaceChildren.apply(body, nodes);
      root.setAttribute("data-finder-key", fragment.key);
      count.textContent = fragment.countText;
      renderIncomplete = false;
      finish(mine);
    }, COUNT_DELAY_MS);
  }

  function load(search) {
    cancelPending();
    var mine = seq;
    var ctrl = new AbortController();
    controller = ctrl;
    inflightSearch = search;
    var root = resultsRoot();
    if (root) {
      setBusy(busyTarget(root));
    }
    window
      .fetch("/finder/" + search, {
        signal: ctrl.signal,
        credentials: "same-origin",
        headers: { Accept: "text/html" },
      })
      .then(function (response) {
        if (!response.ok) {
          throw new Error("finder: HTTP " + response.status);
        }
        return response.text();
      })
      .then(function (html) {
        if (!owns(mine, search)) {
          finish(mine); // only clears state when this is still the latest request
          return;
        }
        var fragment = parseFragment(html);
        if (!fragment) {
          throw new Error("finder: unusable fragment");
        }
        commit(mine, search, fragment);
      })
      .catch(function () {
        if (ctrl.signal.aborted || !owns(mine, search)) {
          return; // superseded or lifecycle-aborted: stay silent
        }
        finish(mine);
        fallback(search);
      });
  }

  // The normalized filter key for a search string, matching the server's
  // filter_key(): first value per key, unknown radio values fall back to the
  // server-emitted defaults, checkboxes only for the exact value "1".
  function radioValues(name) {
    var values = [];
    var inputs = form.querySelectorAll('input[type="radio"]');
    for (var i = 0; i < inputs.length; i++) {
      if (inputs[i].name === name) {
        values.push(inputs[i].value);
      }
    }
    return values;
  }

  function expectedKey(search) {
    var params = new URLSearchParams(search);
    var parts = [];
    RADIOS.forEach(function (name) {
      var all = params.getAll(name);
      var value = all.length ? all[0] : null;
      if (value === null || radioValues(name).indexOf(value) === -1) {
        value = form.getAttribute("data-default-" + name);
      }
      parts.push(name + "=" + value);
    });
    BOXES.forEach(function (name) {
      var all = params.getAll(name);
      if (all.length && all[0] === "1") {
        parts.push(name + "=1");
      }
    });
    return parts.join("&");
  }

  function formKey() {
    var params = new URLSearchParams();
    var data = new FormData(form);
    RADIOS.concat(BOXES).forEach(function (name) {
      var value = data.get(name);
      if (value !== null) {
        params.append(name, value);
      }
    });
    return expectedKey("?" + params.toString());
  }

  function applyKey(key) {
    var wanted = {};
    key.split("&").forEach(function (pair) {
      var at = pair.indexOf("=");
      wanted[pair.slice(0, at)] = pair.slice(at + 1);
    });
    var inputs = form.querySelectorAll("input");
    for (var i = 0; i < inputs.length; i++) {
      var input = inputs[i];
      if (input.type === "radio") {
        input.checked = wanted[input.name] === input.value;
      } else if (input.type === "checkbox") {
        input.checked = wanted[input.name] === "1";
      }
    }
  }

  // Bring the controls and the results back in line with the current URL
  // (after a back-forward cache restore or a same-document history move).
  function reconcile() {
    var search = window.location.search;
    var key = expectedKey(search);
    var root = resultsRoot();
    var shownKey = root ? root.getAttribute("data-finder-key") : null;
    if (formKey() === key && shownKey === key && !renderIncomplete) {
      return;
    }
    if (controller && inflightSearch === search) {
      return; // already fetching this exact URL
    }
    applyKey(key);
    load(search);
  }

  form.addEventListener("change", function () {
    var query = new URLSearchParams(new FormData(form)).toString();
    window.history.replaceState(null, "", "/?" + query);
    load(window.location.search);
  });

  window.addEventListener("pagehide", function () {
    cancelPending();
  });

  window.addEventListener("pageshow", function (event) {
    if (event.persisted) {
      reconcile();
    }
  });

  window.addEventListener("popstate", reconcile);
})();
