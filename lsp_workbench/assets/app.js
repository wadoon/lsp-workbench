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

  function safeUrl(url) {
    if (typeof url !== "string") {
      return false;
    }
    var lower = url.toLowerCase();
    if (lower.indexOf("http://") !== 0 && lower.indexOf("https://") !== 0) {
      return false;
    }
    var match = /^https?:\/\/[^\s\x00-\x1f\x7f"'<>`\\]+$/i.exec(url);
    return match !== null && match[0] === url;
  }

  function parseLink(text, start) {
    var depth = 1;
    var closeLabel = start + 1;
    while (closeLabel < text.length) {
      var labelChar = text.charAt(closeLabel);
      if (labelChar === "[") {
        depth += 1;
      } else if (labelChar === "]") {
        depth -= 1;
        if (depth === 0) {
          break;
        }
      }
      closeLabel += 1;
    }
    if (depth !== 0) {
      return null;
    }
    if (closeLabel + 1 >= text.length || text.charAt(closeLabel + 1) !== "(") {
      return null;
    }
    var parenDepth = 1;
    var cursor = closeLabel + 2;
    while (cursor < text.length) {
      var parenChar = text.charAt(cursor);
      if (parenChar === "(") {
        parenDepth += 1;
      } else if (parenChar === ")") {
        parenDepth -= 1;
        if (parenDepth === 0) {
          return {
            label: text.slice(start + 1, closeLabel),
            url: text.slice(closeLabel + 2, cursor),
            end: cursor + 1,
          };
        }
      }
      cursor += 1;
    }
    return null;
  }

  function renderInline(text, parent, depth) {
    depth = depth || 0;
    if (depth > 20) {
      parent.appendChild(document.createTextNode(String(text)));
      return;
    }
    var i = 0;
    var length = text.length;
    while (i < length) {
      var ch = text.charAt(i);
      if (ch === "`") {
        var runEnd = i;
        while (runEnd < length && text.charAt(runEnd) === "`") {
          runEnd += 1;
        }
        var ticks = text.slice(i, runEnd);
        var close = text.indexOf(ticks, runEnd);
        if (close !== -1) {
          var code = document.createElement("code");
          code.textContent = text.slice(runEnd, close);
          parent.appendChild(code);
          i = close + ticks.length;
        } else {
          parent.appendChild(document.createTextNode(ticks));
          i = runEnd;
        }
        continue;
      }
      if (ch === "!" && i + 1 < length && text.charAt(i + 1) === "[") {
        var imageLink = parseLink(text, i + 1);
        if (imageLink !== null) {
          parent.appendChild(document.createTextNode(imageLink.label));
          i = imageLink.end;
          continue;
        }
      }
      if (ch === "[") {
        var link = parseLink(text, i);
        if (link !== null) {
          if (safeUrl(link.url)) {
            var anchor = document.createElement("a");
            anchor.setAttribute("href", link.url);
            anchor.setAttribute("rel", "noopener");
            renderInline(link.label, anchor, depth + 1);
            parent.appendChild(anchor);
          } else {
            renderInline(link.label, parent, depth + 1);
          }
          i = link.end;
          continue;
        }
      }
      if (ch === "*") {
        if (i + 1 < length && text.charAt(i + 1) === "*") {
          var boldClose = text.indexOf("**", i + 2);
          if (boldClose !== -1 && boldClose > i + 2) {
            var strong = document.createElement("strong");
            renderInline(text.slice(i + 2, boldClose), strong, depth + 1);
            parent.appendChild(strong);
            i = boldClose + 2;
            continue;
          }
          parent.appendChild(document.createTextNode("**"));
          i += 2;
          continue;
        }
        var emClose = text.indexOf("*", i + 1);
        if (emClose !== -1 && emClose > i + 1) {
          var em = document.createElement("em");
          renderInline(text.slice(i + 1, emClose), em, depth + 1);
          parent.appendChild(em);
          i = emClose + 1;
          continue;
        }
        parent.appendChild(document.createTextNode("*"));
        i += 1;
        continue;
      }
      parent.appendChild(document.createTextNode(ch));
      i += 1;
    }
  }

  var FENCE_OPEN = /^[ \t]{0,3}(`{3,}|~{3,})(.*)$/;
  var HEADING = /^[ \t]{0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$/;
  var BLOCKQUOTE = /^[ \t]{0,3}>[ \t]?(.*)$/;
  var UNORDERED_ITEM = /^([ \t]*)([-*+])\s+(.*)$/;
  var ORDERED_ITEM = /^([ \t]*)(\d+)[.)]\s+(.*)$/;
  var LANGUAGE = /^[A-Za-z0-9_+#.-]+$/;

  function indentWidth(whitespace) {
    return whitespace.replace(/\t/g, "    ").length;
  }

  function matchListItem(line) {
    var match = UNORDERED_ITEM.exec(line);
    if (match !== null) {
      return { indent: indentWidth(match[1]), ordered: false, content: match[3] };
    }
    match = ORDERED_ITEM.exec(line);
    if (match !== null) {
      return { indent: indentWidth(match[1]), ordered: true, content: match[3] };
    }
    return null;
  }

  function startsBlock(line) {
    return (
      FENCE_OPEN.test(line) ||
      HEADING.test(line) ||
      BLOCKQUOTE.test(line) ||
      matchListItem(line) !== null
    );
  }

  function renderList(lines, start, baseIndent, depth) {
    var first = matchListItem(lines[start]);
    var ordered = first !== null && first.ordered;
    var list = document.createElement(ordered ? "ol" : "ul");
    var i = start;
    while (i < lines.length) {
      var item = matchListItem(lines[i]);
      if (!item || item.indent !== baseIndent || item.ordered !== ordered) {
        break;
      }
      i += 1;
      var li = document.createElement("li");
      renderInline(item.content, li, depth);
      while (i < lines.length) {
        var nested = matchListItem(lines[i]);
        if (!nested || nested.indent <= baseIndent) {
          break;
        }
        var sub = renderList(lines, i, nested.indent, depth + 1);
        li.appendChild(sub.list);
        i = sub.next;
      }
      list.appendChild(li);
    }
    return { list: list, next: i };
  }

  function renderBlocks(lines, parent, depth) {
    depth = depth || 0;
    if (depth > 20) {
      var guard = document.createElement("p");
      guard.textContent = lines.join("\n");
      parent.appendChild(guard);
      return;
    }
    var i = 0;
    var total = lines.length;
    while (i < total) {
      var line = lines[i];
      if (!/\S/.test(line)) {
        i += 1;
        continue;
      }
      var fenceMatch = FENCE_OPEN.exec(line);
      if (fenceMatch !== null) {
        var fenceSeq = fenceMatch[1];
        var fenceChar = fenceSeq.charAt(0);
        var fenceLen = fenceSeq.length;
        var info = fenceMatch[2].trim();
        var closeRe = new RegExp(
          "^[ \\t]{0,3}" + fenceChar + "{" + fenceLen + ",}[ \\t]*$"
        );
        i += 1;
        var codeLines = [];
        while (i < total && !closeRe.test(lines[i])) {
          codeLines.push(lines[i]);
          i += 1;
        }
        if (i < total) {
          i += 1;
        }
        var pre = document.createElement("pre");
        var code = document.createElement("code");
        var language = info ? info.split(/\s+/)[0] : "";
        if (language && LANGUAGE.test(language)) {
          code.className = "language-" + language;
        }
        code.textContent = codeLines.join("\n");
        pre.appendChild(code);
        parent.appendChild(pre);
        continue;
      }
      var headingMatch = HEADING.exec(line);
      if (headingMatch !== null) {
        var level = headingMatch[1].length;
        var heading = document.createElement("h" + level);
        var content = (headingMatch[2] || "").trim();
        content = content.replace(/[ \t]+#+$/, "").trim();
        renderInline(content, heading, depth);
        parent.appendChild(heading);
        i += 1;
        continue;
      }
      var quoteMatch = BLOCKQUOTE.exec(line);
      if (quoteMatch !== null) {
        var quoteLines = [];
        while (i < total) {
          var matched = BLOCKQUOTE.exec(lines[i]);
          if (matched === null) {
            break;
          }
          quoteLines.push(matched[1]);
          i += 1;
        }
        var blockquote = document.createElement("blockquote");
        renderBlocks(quoteLines, blockquote, depth + 1);
        parent.appendChild(blockquote);
        continue;
      }
      var item = matchListItem(line);
      if (item !== null) {
        var listResult = renderList(lines, i, item.indent, depth);
        parent.appendChild(listResult.list);
        i = listResult.next;
        continue;
      }
      var paragraphLines = [];
      while (i < total && /\S/.test(lines[i])) {
        if (paragraphLines.length && startsBlock(lines[i])) {
          break;
        }
        paragraphLines.push(lines[i].trim());
        i += 1;
      }
      var paragraph = document.createElement("p");
      renderInline(paragraphLines.join("\n"), paragraph, depth);
      parent.appendChild(paragraph);
    }
  }

  function renderMarkdown(text) {
    var fragment = document.createDocumentFragment();
    if (typeof text !== "string" || !text) {
      return fragment;
    }
    var lines = text.split(/\r\n|\r|\n/);
    renderBlocks(lines, fragment, 0);
    return fragment;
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
      var hasHover = false;
      if (typeof result.markdown === "string" && result.markdown) {
        hover.appendChild(renderMarkdown(result.markdown));
        hasHover = true;
      }
      if (typeof result.plaintext === "string" && result.plaintext) {
        hover.appendChild(el("pre", null, result.plaintext));
        hasHover = true;
      }
      if (!hasHover) {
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

  function severityName(value) {
    if (value === 1 || value === "1") {
      return "error";
    }
    if (value === 2 || value === "2") {
      return "warning";
    }
    if (value === 3 || value === "3") {
      return "information";
    }
    if (value === 4 || value === "4") {
      return "hint";
    }
    if (typeof value === "string" && value.trim()) {
      return value.trim().toLowerCase().replace(/[^a-z0-9_-]+/g, "-");
    }
    return "error";
  }

  function addDiagnostics(parent, diagnostics) {
    var box = el("div", "action-diagnostics");
    box.appendChild(el("div", "section-label", "Diagnostics"));
    if (!Array.isArray(diagnostics) || !diagnostics.length) {
      box.appendChild(el("p", "muted", "No diagnostics."));
      parent.appendChild(box);
      return;
    }
    var list = el("ul", "details-list action-diagnostics-list");
    diagnostics.forEach(function (diag) {
      if (!diag || typeof diag !== "object") {
        return;
      }
      var li = el("li", "diag-item");
      var range = diag.range && typeof diag.range === "object" ? diag.range : {};
      var start = range.start && typeof range.start === "object" ? range.start : {};
      var end = range.end && typeof range.end === "object" ? range.end : {};
      var sl = Number(start.line) || 0;
      var sc = Number(start.character) || 0;
      var eline = end.line === null || end.line === undefined ? sl : Number(end.line);
      var echar = end.character === null || end.character === undefined ? sc : Number(end.character);
      if (isNaN(eline)) {
        eline = sl;
      }
      if (isNaN(echar)) {
        echar = sc;
      }
      var severity = severityName(diag.severity);
      li.appendChild(el("span", "badge diag-" + severity, severity));
      pushText(li, " " + (diag.message || ""));
      if (diag.code !== undefined && diag.code !== null && diag.code !== "") {
        li.appendChild(document.createTextNode(" "));
        li.appendChild(el("code", null, String(diag.code)));
      }
      var source = typeof diag.source === "string" && diag.source ? " (" + diag.source + ")" : "";
      li.appendChild(
        el(
          "span",
          "muted",
          " " + (sl + 1) + ":" + (sc + 1) + "-" + (eline + 1) + ":" + (echar + 1) + source
        )
      );
      list.appendChild(li);
    });
    box.appendChild(list);
    parent.appendChild(box);
  }

  function probePosition(probe) {
    if (!probe || typeof probe !== "object") {
      return null;
    }
    if (Array.isArray(probe.position) && probe.position.length >= 2) {
      return {
        line: Number(probe.position[0]) || 0,
        character: Number(probe.position[1]) || 0,
      };
    }
    if (Array.isArray(probe.range) && probe.range.length >= 2) {
      return {
        line: Number(probe.range[0]) || 0,
        character: Number(probe.range[1]) || 0,
      };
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
    var probePos = probePosition(found.probe);
    if (probePos !== null) {
      var link = el("a", "probe-link", "Back to probe at " + probePos.line + ":" + probePos.character);
      var hashParts = ["pos=" + probePos.line + ":" + probePos.character];
      if (found.method) {
        hashParts.push("method=" + encodeURIComponent(found.method));
      }
      hashParts.push("action=" + found.index);
      link.setAttribute("href", "#" + hashParts.join("&"));
      link.setAttribute("data-pos", probePos.line + ":" + probePos.character);
      link.setAttribute("data-method", found.method || "");
      var row = el("p", "probe-link-row");
      row.appendChild(link);
      section.appendChild(row);
    }
    addDiagnostics(section, found.action.diagnostics);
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

  function parsePosAttr(text) {
    if (typeof text !== "string") {
      return null;
    }
    var parts = text.split(":");
    var line = Number(parts[0]);
    var character = Number(parts[1]);
    if (isNaN(line) || isNaN(character)) {
      return null;
    }
    return { line: line, character: character };
  }

  function posLessOrEqual(a, b) {
    return a.line < b.line || (a.line === b.line && a.character <= b.character);
  }

  function posLessThan(a, b) {
    return a.line < b.line || (a.line === b.line && a.character < b.character);
  }

  function sourceHighlightRanges(line, character) {
    var ranges = [];
    var probes = probesAt(line, character);
    var path = DATA.path;
    var uri = DATA.uri;
    var definitionMethods = {
      "textDocument/definition": true,
      "textDocument/declaration": true,
      "textDocument/typeDefinition": true,
      "textDocument/implementation": true,
    };

    function targetsCurrent(location) {
      if (!location || typeof location !== "object") {
        return false;
      }
      if (typeof path === "string" && path) {
        if (location.workspace_path === path || location.path === path) {
          return true;
        }
      }
      if (typeof uri === "string" && uri && location.uri === uri) {
        return true;
      }
      return false;
    }

    probes.forEach(function (probe) {
      var results = probe && probe.results && typeof probe.results === "object" ? probe.results : {};
      sortedMethods(results).forEach(function (method) {
        var outcome = results[method];
        if (!outcome || outcome.status !== "ok" || !outcome.result || typeof outcome.result !== "object") {
          return;
        }
        var result = outcome.result;
        if (method === "textDocument/documentHighlight" || result.kind === "highlights") {
          if (Array.isArray(result.highlights)) {
            result.highlights.forEach(function (item) {
              if (!item || typeof item !== "object") {
                return;
              }
              var sl = Number(item.start_line) || 0;
              var sc = Number(item.start_character) || 0;
              var el = item.end_line === null || item.end_line === undefined ? sl : Number(item.end_line);
              var ec = item.end_character === null || item.end_character === undefined ? sc : Number(item.end_character);
              if (isNaN(el)) {
                el = sl;
              }
              if (isNaN(ec)) {
                ec = sc;
              }
              ranges.push({ kind: "highlight", sl: sl, sc: sc, el: el, ec: ec });
            });
          }
        } else if (definitionMethods[method] || method === "textDocument/references" || result.kind === "locations") {
          var kind = definitionMethods[method] ? "definition" : "reference";
          if (Array.isArray(result.locations)) {
            result.locations.forEach(function (location) {
              if (!targetsCurrent(location)) {
                return;
              }
              var sl = Number(location.line) || 0;
              var sc = Number(location.character) || 0;
              var el = location.end_line === null || location.end_line === undefined ? sl : Number(location.end_line);
              var ec = location.end_character === null || location.end_character === undefined ? sc : Number(location.end_character);
              if (isNaN(el)) {
                el = sl;
              }
              if (isNaN(ec)) {
                ec = sc;
              }
              ranges.push({ kind: kind, sl: sl, sc: sc, el: el, ec: ec });
            });
          }
        }
      });
    });
    return ranges;
  }

  function applySourceState(state) {
    var source = document.querySelector(".source-lines");
    if (!source) {
      return;
    }
    var spans = source.querySelectorAll("span[data-pos]");
    var wrappers = source.querySelectorAll(".hl");
    var i;
    for (i = 0; i < spans.length; i += 1) {
      spans[i].classList.remove("is-selected", "js-hl-highlight", "js-hl-definition", "js-hl-reference");
    }
    for (i = 0; i < wrappers.length; i += 1) {
      wrappers[i].classList.remove("hl-active");
    }
    if (!state || state.mode !== "selection") {
      return;
    }
    var line = Number(state.line) || 0;
    var character = Number(state.character) || 0;
    var selectedPos = { line: line, character: character };
    var ranges = sourceHighlightRanges(line, character);

    function rangeMatches(sl, sc, el, ec, kind) {
      for (var r = 0; r < ranges.length; r += 1) {
        var range = ranges[r];
        if (kind && range.kind !== kind) {
          continue;
        }
        if (range.sl === sl && range.sc === sc && range.el === el && range.ec === ec) {
          return true;
        }
      }
      return false;
    }

    for (i = 0; i < wrappers.length; i += 1) {
      var startAttr = parsePosAttr(wrappers[i].getAttribute("data-hl-start"));
      var endAttr = parsePosAttr(wrappers[i].getAttribute("data-hl-end"));
      if (!startAttr || !endAttr) {
        continue;
      }
      var kinds = (wrappers[i].getAttribute("data-hl-kind") || "").split(",");
      for (var k = 0; k < kinds.length; k += 1) {
        if (rangeMatches(startAttr.line, startAttr.character, endAttr.line, endAttr.character, kinds[k])) {
          wrappers[i].classList.add("hl-active");
          break;
        }
      }
    }
    for (i = 0; i < spans.length; i += 1) {
      var span = spans[i];
      var startPos = parsePosAttr(span.getAttribute("data-pos"));
      if (!startPos) {
        continue;
      }
      var endPos = parsePosAttr(span.getAttribute("data-end-pos")) || startPos;
      if (
        samePair([startPos.line, startPos.character], line, character) ||
        (posLessOrEqual(startPos, selectedPos) && posLessThan(selectedPos, endPos))
      ) {
        span.classList.add("is-selected");
      }
      if (span.hasAttribute("data-end-pos")) {
        for (var r2 = 0; r2 < ranges.length; r2 += 1) {
          var hr = ranges[r2];
          var rangeStart = { line: hr.sl, character: hr.sc };
          var rangeEnd = { line: hr.el, character: hr.ec };
          if (posLessOrEqual(startPos, rangeEnd) && posLessOrEqual(rangeStart, endPos)) {
            span.classList.add("js-hl-" + hr.kind);
          }
        }
      }
    }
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
    applySourceState(current);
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
          method: positioned.getAttribute("data-method") || null,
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
