(function () {
  "use strict";

  var dataEl = document.getElementById("lsp-data");
  var stateEl = document.getElementById("lsp-state");
  var DATA = {};
  var STATE = { mode: "default" };
  try {
    DATA = JSON.parse((dataEl && dataEl.textContent) || "{}");
  } catch (err) {
    DATA = {};
  }
  try {
    STATE = JSON.parse((stateEl && stateEl.textContent) || '{"mode":"default"}');
  } catch (err) {
    STATE = { mode: "default" };
  }

  var main = document.querySelector(".lsp-report");
  var details = document.getElementById("details-content");
  var toggleButton = document.getElementById("toggle-all");
  var current = normalizeState(STATE);
  var lastSelection = null;

  if (!details || !main) {
    return;
  }

  function normalizeState(state) {
    if (!state || typeof state !== "object") {
      return { mode: "default" };
    }
    if (state.mode === "all") {
      return { mode: "all" };
    }
    if (state.mode === "selection") {
      var method = typeof state.method === "string" && state.method ? state.method : null;
      var action = typeof state.action === "number" && !isNaN(state.action) ? state.action : null;
      return {
        mode: "selection",
        line: Number(state.line) || 0,
        character: Number(state.character) || 0,
        method: method,
        action: action,
      };
    }
    return { mode: "default" };
  }

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    if (text !== undefined && text !== null) {
      node.textContent = String(text);
    }
    return node;
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function pushText(parent, text) {
    parent.appendChild(document.createTextNode(String(text)));
  }

  function probeList() {
    return Array.isArray(DATA.probes) ? DATA.probes : [];
  }

  function probeById(probeId) {
    var probes = probeList();
    for (var i = 0; i < probes.length; i += 1) {
      if (probes[i] && probes[i].probe_id === probeId) {
        return probes[i];
      }
    }
    return null;
  }

  function samePair(list, line, character) {
    return Array.isArray(list) && list.length >= 2 && Number(list[0]) === line && Number(list[1]) === character;
  }

  function probesAt(line, character) {
    var probes = probeList();
    var positionMatches = [];
    var rangeStartMatches = [];
    var rangeContainingMatches = [];
    for (var i = 0; i < probes.length; i += 1) {
      var probe = probes[i];
      if (!probe) {
        continue;
      }
      if (probe.kind === "position" && samePair(probe.position, line, character)) {
        positionMatches.push(probe);
      } else if (probe.kind === "range" && Array.isArray(probe.range) && probe.range.length >= 4) {
        var sl = Number(probe.range[0]) || 0;
        var sc = Number(probe.range[1]) || 0;
        var el = probe.range[2] === null || probe.range[2] === undefined ? sl : Number(probe.range[2]);
        var ec = probe.range[3] === null || probe.range[3] === undefined ? sc : Number(probe.range[3]);
        if (isNaN(el)) {
          el = sl;
        }
        if (isNaN(ec)) {
          ec = sc;
        }
        if (sl === line && sc === character) {
          rangeStartMatches.push(probe);
        } else if (
          (sl < line || (sl === line && sc <= character)) &&
          (line < el || (line === el && character <= ec))
        ) {
          rangeContainingMatches.push(probe);
        }
      }
    }
    return positionMatches.concat(rangeStartMatches, rangeContainingMatches);
  }

  function sortedMethods(results) {
    if (!results || typeof results !== "object") {
      return [];
    }
    return Object.keys(results).sort();
  }

  function addEditPreviews(parent, previews) {
    if (!Array.isArray(previews)) {
      return;
    }
    previews.forEach(function (preview) {
      if (!preview || typeof preview !== "object") {
        return;
      }
      var box = el("div", "edit-preview");
      var path = preview.workspace_path || preview.path || preview.uri || "";
      var meta = path + ":" + (Number(preview.start_line) + 1) + ":" + Number(preview.start_character) +
        " - " + (Number(preview.end_line) + 1) + ":" + Number(preview.end_character) + " (" + (preview.kind || "edit") + ")";
      box.appendChild(el("div", "edit-meta", meta));
      box.appendChild(el("div", "edit-old-label", "old"));
      box.appendChild(el("pre", "edit-old", preview.old_text === null || preview.old_text === undefined ? "(not available)" : preview.old_text));
      box.appendChild(el("div", "edit-new-label", "new"));
      box.appendChild(el("pre", "edit-new", preview.new_text === null || preview.new_text === undefined ? "" : preview.new_text));
      parent.appendChild(box);
    });
  }

  function addLocation(parent, location) {
    if (!location || typeof location !== "object") {
      return;
    }
    var item = el("div", "loc");
    var path = location.workspace_path || location.path || location.uri || "(unknown)";
    var label = path + ":" + (Number(location.line) + 1) + ":" + (Number(location.character) + 1);
    item.appendChild(el("span", location.in_workspace === false ? "loc-path" : "loc-link", label));
    if (location.in_workspace === false) {
      item.appendChild(document.createTextNode(" "));
      item.appendChild(el("span", "badge", "outside workspace"));
    }
    if (typeof location.snippet === "string") {
      item.appendChild(el("pre", "snippet", location.snippet));
    } else {
      item.appendChild(el("span", "muted", "snippet unavailable"));
    }
    parent.appendChild(item);
  }

  function addAction(parent, action, index) {
    var item = el("li", "action");
    item.setAttribute("data-action-index", String(index));
    item.appendChild(el("span", "action-title", action.title || "(untitled action)"));
    if (action.kind) {
      item.appendChild(document.createTextNode(" "));
      item.appendChild(el("span", "badge", action.kind));
    }
    if (action.preferred) {
      item.appendChild(document.createTextNode(" "));
      item.appendChild(el("span", "badge", "preferred"));
    }
    if (action.edit_preview && action.edit_preview.length) {
      addEditPreviews(item, action.edit_preview);
    }
    if (action.command && typeof action.command === "object") {
      item.appendChild(el("pre", "command-preview", JSON.stringify(action.command, null, 2)));
    }
    parent.appendChild(item);
  }

  function resultView(result) {
    var wrap = el("div", "result-view");
    if (result === null || result === undefined) {
      wrap.appendChild(el("span", "muted", "null"));
      return wrap;
    }
    if (typeof result !== "object") {
      wrap.appendChild(el("pre", null, String(result)));
      return wrap;
    }
    var kind = result.kind;
    if (kind === "hover") {
      var hover = el("div", "hover-markdown");
      var markdown = result.markdown || result.plaintext;
      if (typeof markdown === "string") {
        hover.appendChild(el("pre", null, markdown));
      } else {
        hover.appendChild(el("span", "muted", "(empty hover)"));
      }
      wrap.appendChild(hover);
      return wrap;
    }
    if (kind === "locations" && Array.isArray(result.locations)) {
      var locs = el("div", "locations");
      if (!result.locations.length) {
        locs.appendChild(el("span", "muted", "No locations."));
      }
      result.locations.forEach(function (loc) {
        addLocation(locs, loc);
      });
      wrap.appendChild(locs);
      return wrap;
    }
    if (kind === "highlights" && Array.isArray(result.highlights)) {
      var hl = el("ul", "details-list");
      result.highlights.forEach(function (item) {
        hl.appendChild(el("li", null, "line " + (Number(item.start_line) + 1) + ":" + item.start_character + " - " + (Number(item.end_line) + 1) + ":" + item.end_character));
      });
      wrap.appendChild(hl);
      return wrap;
    }
    if (kind === "code_actions" && Array.isArray(result.actions)) {
      var actions = el("ol", "actions action-list");
      if (!result.actions.length) {
        actions.appendChild(el("li", "muted", "No code actions."));
      }
      result.actions.forEach(function (action, index) {
        addAction(actions, action || {}, index);
      });
      wrap.appendChild(actions);
      return wrap;
    }
    if (kind === "completion" && Array.isArray(result.items)) {
      var items = el("ul", "details-list");
      if (!result.items.length) {
        items.appendChild(el("li", "muted", "No completion items."));
      }
      result.items.forEach(function (item) {
        var li = el("li");
        li.appendChild(el("code", null, item.label || ""));
        if (item.detail) {
          pushText(li, " — " + item.detail);
        }
        if (item.documentation) {
          li.appendChild(el("pre", null, item.documentation));
        }
        items.appendChild(li);
      });
      wrap.appendChild(items);
      return wrap;
    }
    if (kind === "signature_help" && Array.isArray(result.signatures)) {
      var sigs = el("ul", "details-list");
      result.signatures.forEach(function (sig) {
        var li = el("li");
        li.appendChild(el("code", null, sig.label || ""));
        if (sig.documentation) {
          li.appendChild(el("pre", null, sig.documentation));
        }
        sigs.appendChild(li);
      });
      wrap.appendChild(sigs);
      return wrap;
    }
    if (kind === "edits" && Array.isArray(result.edits)) {
      addEditPreviews(wrap, result.edits);
      return wrap;
    }
    if (kind === "document_symbols" && Array.isArray(result.symbols)) {
      var symList = el("ul", "details-list");
      result.symbols.forEach(function (symbol) {
        symList.appendChild(el("li", null, (symbol.name || "") + " (kind " + (symbol.kind === null || symbol.kind === undefined ? "?" : symbol.kind) + ")"));
      });
      wrap.appendChild(symList);
      return wrap;
    }
    if (kind === "workspace_symbols" && Array.isArray(result.symbols)) {
      var wsList = el("ul", "details-list");
      result.symbols.forEach(function (symbol) {
        var li = el("li");
        li.appendChild(el("span", null, symbol.name || ""));
        if (symbol.location) {
          addLocation(li, symbol.location);
        }
        wsList.appendChild(li);
      });
      wrap.appendChild(wsList);
      return wrap;
    }
    if (kind === "code_lenses" && Array.isArray(result.lenses)) {
      var lenses = el("ul", "details-list");
      result.lenses.forEach(function (lens) {
        lenses.appendChild(el("li", null, (lens.title || "(lens)") + " at line " + (Number(lens.range && lens.range.start_line) + 1)));
      });
      wrap.appendChild(lenses);
      return wrap;
    }
    if (kind === "inlay_hints" && Array.isArray(result.hints)) {
      var hints = el("ul", "details-list");
      result.hints.forEach(function (hint) {
        hints.appendChild(el("li", null, (hint.label || "") + " at " + (Number(hint.line) + 1) + ":" + Number(hint.character)));
      });
      wrap.appendChild(hints);
      return wrap;
    }
    if (kind === "document_links" && Array.isArray(result.links)) {
      var links = el("ul", "details-list");
      result.links.forEach(function (link) {
        var li = el("li");
        li.appendChild(el("span", null, link.workspace_path || link.path || link.target || "(link)"));
        links.appendChild(li);
      });
      wrap.appendChild(links);
      return wrap;
    }
    if (kind === "document_colors" && Array.isArray(result.colors)) {
      var colors = el("ul", "details-list");
      result.colors.forEach(function (color) {
        colors.appendChild(el("li", null, "rgba(" + color.red + ", " + color.green + ", " + color.blue + ", " + color.alpha + ") at line " + (Number(color.start_line) + 1)));
      });
      wrap.appendChild(colors);
      return wrap;
    }
    if (kind === "folding_ranges" && Array.isArray(result.ranges)) {
      var folds = el("ul", "details-list");
      result.ranges.forEach(function (range) {
        folds.appendChild(el("li", null, "lines " + (Number(range.start_line) + 1) + "–" + (Number(range.end_line) + 1)));
      });
      wrap.appendChild(folds);
      return wrap;
    }
    if (kind === "diagnostics" && Array.isArray(result.diagnostics)) {
      var diags = el("ul", "details-list");
      result.diagnostics.forEach(function (diag) {
        diags.appendChild(el("li", null, diag.message || ""));
      });
      wrap.appendChild(diags);
      return wrap;
    }
    if (kind === "semantic_tokens" && Array.isArray(result.tokens)) {
      wrap.appendChild(el("span", "muted", String(result.tokens.length) + " tokens"));
      return wrap;
    }
    wrap.appendChild(el("pre", null, JSON.stringify(result, null, 2)));
    return wrap;
  }

  function outcomeView(method, outcome) {
    if (!outcome || typeof outcome !== "object") {
      outcome = { status: "unknown", result: null, error: null };
    }
    var status = outcome.status || "unknown";
    var box = el("div", "outcome outcome-" + status);
    var head = el("div", "outcome-head");
    head.appendChild(el("span", "method", method || ""));
    head.appendChild(el("span", "status status-" + status, status));
    box.appendChild(head);
    var body = el("div", "outcome-body");
    if (status === "ok") {
      body.appendChild(resultView(outcome.result));
    } else if (outcome.error) {
      var message = outcome.error && outcome.error.message !== undefined ? outcome.error.message : JSON.stringify(outcome.error);
      if (outcome.error && outcome.error.code !== undefined && outcome.error.code !== null) {
        message = "[" + outcome.error.code + "] " + message;
      }
      body.appendChild(el("pre", "error-message", message));
    } else {
      body.appendChild(el("span", "muted", "status: " + status));
    }
    box.appendChild(body);
    return box;
  }

  function probeView(probe, methodFilter) {
    var section = el("section", "probe");
    section.setAttribute("data-probe", probe.probe_id || "");
    section.appendChild(el("h3", "probe-id", probe.probe_id || "(probe)"));
    var target = el("div", "probe-target");
    if (Array.isArray(probe.position)) {
      target.textContent = "position " + probe.position[0] + ":" + probe.position[1];
    } else if (Array.isArray(probe.range)) {
      target.textContent = "range " + probe.range.join(":");
    }
    section.appendChild(target);
    var results = probe.results && typeof probe.results === "object" ? probe.results : {};
    var methods = sortedMethods(results);
    if (methodFilter) {
      methods = methods.filter(function (method) {
        return method === methodFilter;
      });
    }
    if (!methods.length) {
      section.appendChild(el("span", "muted", "No result for this selection."));
    }
    methods.forEach(function (method) {
      section.appendChild(outcomeView(method, results[method]));
    });
    return section;
  }

  function findAction(probes, actionIndex) {
    for (var i = 0; i < probes.length; i += 1) {
      var probe = probes[i];
      if (!probe || !probe.results) {
        continue;
      }
      var methods = sortedMethods(probe.results);
      for (var j = 0; j < methods.length; j += 1) {
        var method = methods[j];
        var outcome = probe.results[method];
        if (!outcome || outcome.status !== "ok" || !outcome.result) {
          continue;
        }
        if (outcome.result.kind === "code_actions" && Array.isArray(outcome.result.actions)) {
          var actions = outcome.result.actions;
          for (var k = 0; k < actions.length; k += 1) {
            if (k === actionIndex) {
              return { probe: probe, method: method, outcome: outcome, action: actions[k], index: k };
            }
          }
        }
      }
    }
    return null;
  }

  function actionDetailView(found) {
    var section = el("section", "selected-action");
    section.setAttribute("data-action-index", String(found.index));
    section.setAttribute("data-probe", found.probe.probe_id || "");
    section.appendChild(el("h3", null, "Selected code action: " + (found.action.title || "(untitled action)")));
    var meta = el("div", "selection-meta");
    meta.textContent = "kind: " + (found.action.kind || "(none)") + (found.action.preferred ? " · preferred" : "");
    section.appendChild(meta);
    if (found.action.disabled && found.action.disabled.reason) {
      section.appendChild(el("div", "muted", "Disabled: " + found.action.disabled.reason));
    }
    addEditPreviews(section, found.action.edit_preview);
    if (found.action.command) {
      section.appendChild(el("pre", "command-preview", JSON.stringify(found.action.command, null, 2)));
    }
    return section;
  }

  function defaultView() {
    var wrap = el("div", "details-empty");
    wrap.appendChild(el("p", null, "Click a token, diagnostic, lens, or action chip to inspect server responses. Use Show all probes to view every probe outcome."));
    var summary = DATA.summary && typeof DATA.summary === "object" ? DATA.summary : {};
    var counts = Object.keys(summary).sort();
    var list = el("ul", "details-list");
    counts.forEach(function (key) {
      list.appendChild(el("li", null, key + ": " + summary[key]));
    });
    wrap.appendChild(list);
    return wrap;
  }

  function allView() {
    var fragment = document.createDocumentFragment();
    var probes = probeList();
    if (!probes.length) {
      fragment.appendChild(el("div", "details-empty", "No probes were recorded."));
      return fragment;
    }
    probes.forEach(function (probe) {
      if (probe) {
        fragment.appendChild(probeView(probe));
      }
    });
    return fragment;
  }

  function selectionView(state) {
    var fragment = document.createDocumentFragment();
    var header = el("div", "selection-header");
    header.textContent = "Selection line " + state.line + ", character " + state.character;
    fragment.appendChild(header);
    var probes = probesAt(state.line, state.character);
    var foundAction = state.action !== null ? findAction(probes, state.action) : null;
    if (foundAction) {
      fragment.appendChild(actionDetailView(foundAction));
    }
    if (state.method) {
      var found = false;
      for (var i = 0; i < probes.length; i += 1) {
        var results = probes[i].results || {};
        if (Object.prototype.hasOwnProperty.call(results, state.method)) {
          fragment.appendChild(outcomeView(state.method, results[state.method]));
          found = true;
          break;
        }
      }
      if (!found) {
        var docResults = DATA.document_results || {};
        if (Object.prototype.hasOwnProperty.call(docResults, state.method)) {
          fragment.appendChild(outcomeView(state.method, docResults[state.method]));
          found = true;
        }
      }
      if (!found) {
        fragment.appendChild(el("div", "details-empty", "No result for " + state.method + " at this position."));
      }
      return fragment;
    }
    if (!probes.length) {
      fragment.appendChild(el("div", "details-empty", "No probe at line " + state.line + ", character " + state.character + "."));
      return fragment;
    }
    probes.forEach(function (probe) {
      fragment.appendChild(probeView(probe));
    });
    return fragment;
  }

  function render() {
    clear(details);
    main.setAttribute("data-state", current.mode);
    if (current.mode === "all") {
      details.appendChild(allView());
    } else if (current.mode === "selection") {
      details.appendChild(selectionView(current));
    } else {
      details.appendChild(defaultView());
    }
    if (toggleButton) {
      toggleButton.textContent = current.mode === "all" ? "Show selection" : "Show all probes";
    }
  }

  function encodeHash(state) {
    if (state.mode === "all") {
      return "#mode=all";
    }
    if (state.mode !== "selection") {
      return "";
    }
    var parts = ["pos=" + state.line + ":" + state.character];
    if (state.method) {
      parts.push("method=" + encodeURIComponent(state.method));
    }
    if (state.action !== null) {
      parts.push("action=" + state.action);
    }
    return "#" + parts.join("&");
  }

  function updateHash() {
    var next = encodeHash(current);
    if (next) {
      if (window.location.hash !== next) {
        window.location.hash = next;
      }
    } else if (window.location.hash) {
      window.location.hash = "";
    }
  }

  function parseHash() {
    var hash = window.location.hash || "";
    if (hash.charAt(0) === "#") {
      hash = hash.slice(1);
    }
    if (!hash) {
      return null;
    }
    var params = {};
    hash.split("&").forEach(function (part) {
      var eq = part.indexOf("=");
      if (eq === -1) {
        return;
      }
      var key = part.slice(0, eq);
      var value = part.slice(eq + 1);
      try {
        params[key] = decodeURIComponent(value);
      } catch (err) {
        params[key] = value;
      }
    });
    if (params.mode === "all") {
      return { mode: "all" };
    }
    if (params.pos) {
      var pieces = params.pos.split(":");
      var line = Number(pieces[0]);
      var character = Number(pieces[1]);
      if (!isNaN(line) && !isNaN(character)) {
        var action = params.action !== undefined ? Number(params.action) : null;
        return {
          mode: "selection",
          line: line,
          character: character,
          method: params.method || null,
          action: action !== null && !isNaN(action) ? action : null,
        };
      }
    }
    return null;
  }

  function select(state) {
    current = normalizeState(state);
    if (current.mode === "selection") {
      lastSelection = current;
    }
    render();
    updateHash();
  }

  document.addEventListener("click", function (event) {
    var target = event.target;
    if (!target || typeof target.closest !== "function") {
      return;
    }
    var actionButton = target.closest("[data-action-index]");
    if (actionButton && actionButton.tagName === "BUTTON") {
      event.preventDefault();
      var actionIndex = Number(actionButton.getAttribute("data-action-index"));
      var line = Number(actionButton.getAttribute("data-line"));
      var character = Number(actionButton.getAttribute("data-character"));
      if (isNaN(line) || isNaN(character)) {
        var probe = probeById(actionButton.getAttribute("data-probe") || "");
        if (probe) {
          if (Array.isArray(probe.position)) {
            line = Number(probe.position[0]);
            character = Number(probe.position[1]);
          } else if (Array.isArray(probe.range)) {
            line = Number(probe.range[0]);
            character = Number(probe.range[1]);
          }
        }
      }
      if (!isNaN(line) && !isNaN(character) && !isNaN(actionIndex)) {
        select({
          mode: "selection",
          line: line,
          character: character,
          method: actionButton.getAttribute("data-method") || null,
          action: actionIndex,
        });
      }
      return;
    }
    if (toggleButton && target.closest("#toggle-all")) {
      event.preventDefault();
      if (current.mode === "all") {
        select(lastSelection || { mode: "default" });
      } else {
        if (current.mode === "selection") {
          lastSelection = current;
        }
        select({ mode: "all" });
      }
      return;
    }
    var positioned = target.closest("[data-pos]");
    if (positioned) {
      event.preventDefault();
      var pos = positioned.getAttribute("data-pos") || "";
      var pair = pos.split(":");
      var posLine = Number(pair[0]);
      var posCharacter = Number(pair[1]);
      if (!isNaN(posLine) && !isNaN(posCharacter)) {
        select({
          mode: "selection",
          line: posLine,
          character: posCharacter,
          method: null,
          action: null,
        });
      }
    }
  });

  window.addEventListener("hashchange", function () {
    var parsed = parseHash();
    if (parsed) {
      current = normalizeState(parsed);
      if (current.mode === "selection") {
        lastSelection = current;
      }
      render();
    }
  });

  var initialFromHash = parseHash();
  if (initialFromHash) {
    current = normalizeState(initialFromHash);
    if (current.mode === "selection") {
      lastSelection = current;
    }
  }
  render();
})();
