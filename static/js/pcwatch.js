/* PCWATCH front-end behaviour (plain JavaScript, no libraries).
 *
 *  1. Track form  -> fetch() POST to /api/alerts/ and update the page without reloading
 *  2. Remove alert -> fetch() POST to /api/alerts/<id>/delete/
 *  3. Live search  -> fetch() GET  /api/search/?q=... shows suggestions as you type
 *  4. Auto-submit for the sort dropdown
 *
 * Every POST sends Django's CSRF token in the X-CSRFToken header.
 */
(function () {
  "use strict";

  var csrfToken = (document.querySelector('meta[name="csrf-token"]') || {}).content || "";

  function postJSON(url, data) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken, "Accept": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify(data || {}),
    }).then(function (response) {
      return response.json().catch(function () { return {}; }).then(function (body) {
        return { status: response.status, ok: response.ok, body: body };
      });
    });
  }

  function formatRupees(n) {
    return "₹" + Number(n).toLocaleString("en-IN");
  }

  /* ---- 1. Track form ------------------------------------------------- */
  var trackForm = document.querySelector("[data-track-form]");
  if (trackForm) {
    var feedback = document.querySelector(".track-feedback");
    var button = trackForm.querySelector("button");
    var input = trackForm.querySelector("input[name=target_price]");

    var say = function (text, kind, loginUrl) {
      feedback.textContent = text;
      feedback.style.color = kind === "error" ? "#ff5a62" : kind === "ok" ? "#35d07f" : "";
      if (loginUrl) {
        var link = document.createElement("a");
        link.href = loginUrl;
        link.textContent = " Log in";
        link.style.borderBottom = "1px solid #e8202a";
        feedback.appendChild(link);
      }
    };

    trackForm.addEventListener("submit", function (event) {
      event.preventDefault();
      var value = parseInt(input.value, 10);
      // Client-side check for quick feedback. The server validates again (never trust the browser).
      if (!value || value < 1) {
        say("Enter a target price greater than zero.", "error");
        input.focus();
        return;
      }
      button.disabled = true;
      say("Saving...", "");
      postJSON(trackForm.dataset.url, { component: trackForm.dataset.component, target_price: value })
        .then(function (res) {
          if (res.ok) {
            say(res.body.message, "ok");
            button.textContent = "Update";
          } else if (res.status === 401) {
            say(res.body.error, "error", res.body.login_url);
          } else {
            say(res.body.error || "Something went wrong.", "error");
          }
        })
        .catch(function () { say("Network problem. Please try again.", "error"); })
        .then(function () { button.disabled = false; });
    });
  }

  /* ---- 2. Remove alert ----------------------------------------------- */
  document.querySelectorAll("[data-delete-url]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      if (!window.confirm("Remove this alert?")) { return; }
      btn.disabled = true;
      postJSON(btn.dataset.deleteUrl).then(function (res) {
        if (res.ok) {
          var row = btn.closest(btn.dataset.remove || "tr");
          if (row) { row.remove(); }
        } else {
          btn.disabled = false;
          window.alert(res.body.error || "Could not remove the alert.");
        }
      });
    });
  });

  /* ---- 3. Live search suggestions ------------------------------------ */
  var searchInput = document.querySelector("input[data-search-url]");
  if (searchInput) {
    var list = searchInput.form.querySelector(".suggest");
    var timer = null;
    var latest = 0;

    var render = function (results) {
      list.innerHTML = "";
      if (!results.length) { list.hidden = true; return; }
      results.forEach(function (item) {
        var li = document.createElement("li");
        var a = document.createElement("a");
        a.href = item.url;
        var name = document.createElement("span");
        name.textContent = item.name;           // textContent: safe against HTML injection
        var meta = document.createElement("small");
        meta.textContent = item.category + (item.price ? " · from " + formatRupees(item.price) : "");
        a.appendChild(name);
        a.appendChild(meta);
        li.appendChild(a);
        list.appendChild(li);
      });
      list.hidden = false;
    };

    searchInput.addEventListener("input", function () {
      clearTimeout(timer);
      var q = searchInput.value.trim();
      if (q.length < 2) { list.hidden = true; return; }
      timer = setTimeout(function () {
        var id = ++latest;
        fetch(searchInput.dataset.searchUrl + "?q=" + encodeURIComponent(q), { headers: { "Accept": "application/json" } })
          .then(function (r) { return r.json(); })
          .then(function (data) { if (id === latest) { render(data.results); } })   // ignore stale answers
          .catch(function () { list.hidden = true; });
      }, 250);
    });
    document.addEventListener("click", function (e) {
      if (!searchInput.form.contains(e.target)) { list.hidden = true; }
    });
  }

  /* ---- 4. Auto-submit ------------------------------------------------ */
  document.querySelectorAll("[data-autosubmit]").forEach(function (el) {
    el.addEventListener("change", function () {
      var form = el.form || document.getElementById(el.getAttribute("form"));
      if (form) { form.submit(); }
    });
  });
})();
