/* Setup wizard behaviour.
 *
 * Deliberately plain: no build step, no framework, no dependencies. The whole
 * thing is readable top to bottom, which matters more here than cleverness.
 */
(function () {
  "use strict";

  /* Provider-specific guidance. Creating an app password is where most people
     get stuck, and the usual reason is that the option stays hidden until
     two-factor authentication is switched on. So that prerequisite is called
     out as its own step, with its own link, rather than mentioned in passing. */
  var PASSWORD_HELP = {
    gmail:
      "This is <em>not</em> your Gmail password. " +
      '<strong>First,</strong> turn on <a href="https://myaccount.google.com/signinoptions/two-step-verification" ' +
      'target="_blank" rel="noopener">2-Step Verification</a> if it is not on already: ' +
      "Google hides the app-password page entirely until you do. " +
      '<strong>Then</strong> create an app password at <a href="https://myaccount.google.com/apppasswords" ' +
      'target="_blank" rel="noopener">myaccount.google.com/apppasswords</a>. ' +
      "It is 16 characters; the spaces are fine to include.",
    icloud:
      "This is <em>not</em> your Apple ID password. " +
      '<strong>First,</strong> turn on <a href="https://support.apple.com/102660" ' +
      'target="_blank" rel="noopener">two-factor authentication</a>: Apple requires it ' +
      "before app-specific passwords are offered. " +
      '<strong>Then</strong> go to <a href="https://appleid.apple.com" ' +
      'target="_blank" rel="noopener">appleid.apple.com</a> → Sign-In and Security ' +
      "→ App-Specific Passwords.",
    fastmail:
      "This is <em>not</em> your Fastmail password. Create one under Settings → " +
      "Privacy &amp; Security → App Passwords, with IMAP access enabled.",
    yahoo:
      "This is <em>not</em> your Yahoo password. Turn on two-step verification first, " +
      "then create one under Account Security → Generate app password.",
    custom:
      "Most providers need an app-specific password rather than your account password, " +
      "and most require two-factor authentication to be switched on before they will " +
      "issue one. Check your provider's help pages for “IMAP access”.",
  };

  var lodgifyProperties = [];

  function $(id) {
    return document.getElementById(id);
  }

  function setStatus(el, ok, message) {
    el.className = "status " + (ok ? "ok" : "error");
    el.textContent = message;
  }

  function setBusy(el, message) {
    el.className = "status busy";
    el.textContent = message;
  }

  function postJSON(url, body) {
    return fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }).then(function (response) {
      return response.json();
    });
  }

  // -- Provider presets ------------------------------------------------------

  function applyProvider() {
    var key = $("provider").value;
    var preset = window.PROVIDERS[key];
    if (preset) {
      $("imap-host").value = preset.host;
      $("imap-port").value = preset.port;
    }
    $("password-help").innerHTML = PASSWORD_HELP[key] || PASSWORD_HELP.custom;
  }

  /* Select the provider matching an already-saved host, so re-running the
     wizard doesn't reset the user's choice to Gmail. */
  function detectProvider() {
    var host = ($("imap-host").value || "").trim().toLowerCase();
    var matched = "custom";
    Object.keys(window.PROVIDERS).forEach(function (key) {
      if (window.PROVIDERS[key].host === host) {
        matched = key;
      }
    });
    $("provider").value = matched;
    $("password-help").innerHTML = PASSWORD_HELP[matched] || PASSWORD_HELP.custom;
  }

  // -- Property rows ---------------------------------------------------------

  function roomOptions(property) {
    return (property.room_types || [])
      .map(function (room) {
        return '<option value="' + room.room_type_id + '">' + escapeHTML(room.name) + "</option>";
      })
      .join("");
  }

  function escapeHTML(value) {
    var div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML;
  }

  function buildRow(existing) {
    existing = existing || {};
    var row = document.createElement("div");
    row.className = "property-row";

    var listing = document.createElement("input");
    listing.type = "text";
    listing.className = "listing-name";
    listing.placeholder = "Hipcamp listing name";
    listing.value = existing.hipcamp_listing || "";

    var idsWrapper = document.createElement("div");
    idsWrapper.className = "ids";

    if (lodgifyProperties.length) {
      // Auto-fetched: let the user pick real names instead of numeric IDs.
      var propertySelect = document.createElement("select");
      propertySelect.className = "property-select";
      propertySelect.innerHTML = lodgifyProperties
        .map(function (p) {
          return '<option value="' + p.property_id + '">' + escapeHTML(p.name) + "</option>";
        })
        .join("");

      var roomSelect = document.createElement("select");
      roomSelect.className = "room-select";

      function refreshRooms() {
        var selected = lodgifyProperties.filter(function (p) {
          return String(p.property_id) === propertySelect.value;
        })[0];
        var options = selected ? roomOptions(selected) : "";
        // A property with no room types still needs a usable field.
        roomSelect.innerHTML = options || '<option value="">No room types found</option>';
      }

      propertySelect.addEventListener("change", refreshRooms);
      if (existing.property_id) {
        propertySelect.value = String(existing.property_id);
      }
      refreshRooms();
      if (existing.room_type_id) {
        roomSelect.value = String(existing.room_type_id);
      }

      idsWrapper.appendChild(propertySelect);
      idsWrapper.appendChild(roomSelect);
    } else {
      // Manual fallback: the guaranteed path when the API call didn't work.
      var propertyInput = document.createElement("input");
      propertyInput.type = "number";
      propertyInput.className = "property-id";
      propertyInput.placeholder = "Property ID";
      propertyInput.value = existing.property_id || "";

      var roomInput = document.createElement("input");
      roomInput.type = "number";
      roomInput.className = "room-type-id";
      roomInput.placeholder = "Room type ID";
      roomInput.value = existing.room_type_id || "";

      idsWrapper.appendChild(propertyInput);
      idsWrapper.appendChild(roomInput);
    }

    var remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn btn-remove";
    remove.textContent = "Remove";
    remove.setAttribute("aria-label", "Remove this listing");
    remove.addEventListener("click", function () {
      row.remove();
      if (!$("property-rows").children.length) {
        addRow();
      }
    });

    row.appendChild(listing);
    row.appendChild(idsWrapper);
    row.appendChild(remove);
    return row;
  }

  function addRow(existing) {
    $("property-rows").appendChild(buildRow(existing));
  }

  /* Rebuild every row, preserving what the user already typed. Called after a
     successful Lodgify fetch so manual inputs become dropdowns. */
  function rebuildRows() {
    var current = collectProperties(true);
    $("property-rows").innerHTML = "";
    (current.length ? current : [{}]).forEach(addRow);
  }

  function collectProperties(lenient) {
    var rows = Array.prototype.slice.call(
      document.querySelectorAll(".property-row")
    );
    var collected = [];

    rows.forEach(function (row) {
      var listing = row.querySelector(".listing-name").value.trim();
      var propertyField = row.querySelector(".property-select, .property-id");
      var roomField = row.querySelector(".room-select, .room-type-id");
      var propertyId = propertyField ? propertyField.value : "";
      var roomTypeId = roomField ? roomField.value : "";

      if (!lenient && !listing && !propertyId && !roomTypeId) {
        return; // Ignore an entirely blank row on save.
      }
      collected.push({
        hipcamp_listing: listing,
        property_id: propertyId,
        room_type_id: roomTypeId,
      });
    });

    return collected;
  }

  // -- Actions ---------------------------------------------------------------

  function testLodgify() {
    var status = $("lodgify-status");
    setBusy(status, "Contacting Lodgify…");

    postJSON("/api/test-lodgify", { api_key: $("api-key").value })
      .then(function (data) {
        setStatus(status, data.ok, data.message);
        if (data.ok && data.properties && data.properties.length) {
          lodgifyProperties = data.properties;
          $("properties-hint").textContent =
            "Your Lodgify properties are loaded - pick one for each Hipcamp listing.";
          rebuildRows();
        }
      })
      .catch(function () {
        setStatus(status, false, "Could not reach the wizard's own server. Is it still running?");
      });
  }

  function testEmail() {
    var status = $("email-status");
    setBusy(status, "Signing in to your mailbox…");

    postJSON("/api/test-email", {
      imap_host: $("imap-host").value,
      imap_port: $("imap-port").value,
      imap_user: $("imap-user").value,
      imap_password: $("imap-password").value,
    })
      .then(function (data) {
        setStatus(status, data.ok, data.message);
        if (data.ok && data.mailboxes) {
          var select = $("mailbox");
          select.innerHTML = data.mailboxes
            .map(function (name) {
              return '<option value="' + escapeHTML(name) + '">' + escapeHTML(name) + "</option>";
            })
            .join("");
          if (data.mailboxes.indexOf(window.EXISTING_MAILBOX) !== -1) {
            select.value = window.EXISTING_MAILBOX;
          }
          $("mailbox-field").hidden = false;
        }
      })
      .catch(function () {
        setStatus(status, false, "Could not reach the wizard's own server. Is it still running?");
      });
  }

  function save() {
    var status = $("save-status");
    setBusy(status, "Saving…");

    var mailboxField = $("mailbox");
    var mailbox = $("mailbox-field").hidden
      ? window.EXISTING_MAILBOX
      : mailboxField.value;

    postJSON("/api/save", {
      api_key: $("api-key").value,
      imap_host: $("imap-host").value,
      imap_port: $("imap-port").value,
      imap_user: $("imap-user").value,
      imap_password: $("imap-password").value,
      mailbox: mailbox,
      subject_filter: $("subject-filter").value,
      lookback_days: $("lookback").value,
      commission_percent: $("commission").value,
      currency_code: $("currency").value,
      properties: collectProperties(false),
    })
      .then(function (data) {
        if (data.ok) {
          setStatus(status, true, "Saved. You can now set it to run automatically below.");
        } else {
          setStatus(status, false, data.message);
        }
      })
      .catch(function () {
        setStatus(status, false, "Could not reach the wizard's own server. Is it still running?");
      });
  }

  // -- Scheduling ------------------------------------------------------------

  function describeInterval(minutes) {
    if (minutes % 1440 === 0) {
      var days = minutes / 1440;
      return days === 1 ? "once a day" : "every " + days + " days";
    }
    if (minutes % 60 === 0) {
      var hours = minutes / 60;
      return hours === 1 ? "every hour" : "every " + hours + " hours";
    }
    return "every " + minutes + " minutes";
  }

  /* Reflect the real state of the scheduled job. The installed job file is the
     source of truth, so this is read back from the system rather than from
     whatever the user last picked in the dropdown. */
  function renderSchedule(state) {
    var installButton = $("schedule-install");
    var removeButton = $("schedule-uninstall");
    var current = $("schedule-current");
    if (!installButton) {
      return; // Not macOS: the whole section is absent.
    }

    if (state.installed) {
      installButton.textContent = "Change the schedule";
      removeButton.hidden = false;
      current.innerHTML =
        "Automatic syncing is <strong>on</strong>, running " +
        describeInterval(state.interval_minutes) +
        (state.loaded ? "." : ", but macOS reports it is not loaded. Try turning it on again.");
      $("interval").value = String(state.interval_minutes);
    } else {
      installButton.textContent = "Turn on automatic syncing";
      removeButton.hidden = true;
      current.innerHTML =
        "Automatic syncing is <strong>off</strong>. The sync only runs when you run it yourself.";
      $("interval").value = String(window.DEFAULT_INTERVAL || 15);
    }
  }

  function installSchedule() {
    var status = $("schedule-status");
    setBusy(status, "Setting up the schedule…");

    postJSON("/api/schedule/install", { interval_minutes: $("interval").value })
      .then(function (data) {
        setStatus(status, data.ok, data.message);
        renderSchedule(data);
      })
      .catch(function () {
        setStatus(status, false, "Could not reach the wizard's own server. Is it still running?");
      });
  }

  function uninstallSchedule() {
    var status = $("schedule-status");
    setBusy(status, "Turning it off…");

    postJSON("/api/schedule/uninstall", {})
      .then(function (data) {
        setStatus(status, data.ok, data.message);
        renderSchedule(data);
      })
      .catch(function () {
        setStatus(status, false, "Could not reach the wizard's own server. Is it still running?");
      });
  }

  function closeWizard() {
    postJSON("/api/shutdown", {}).catch(function () {
      /* The server exiting mid-request is the expected outcome. */
    });
    document.body.innerHTML =
      '<main><section class="card"><h2>Setup complete</h2>' +
      "<p>You can close this tab. The wizard has stopped.</p></section></main>";
  }

  // -- Wiring ----------------------------------------------------------------

  document.addEventListener("DOMContentLoaded", function () {
    detectProvider();
    $("provider").addEventListener("change", applyProvider);
    $("test-lodgify").addEventListener("click", testLodgify);
    $("test-email").addEventListener("click", testEmail);
    $("add-property").addEventListener("click", function () {
      addRow();
    });
    $("save").addEventListener("click", save);
    $("close-wizard").addEventListener("click", closeWizard);

    if ($("schedule-install")) {
      $("schedule-install").addEventListener("click", installSchedule);
      $("schedule-uninstall").addEventListener("click", uninstallSchedule);
      renderSchedule(window.SCHEDULE || { installed: false });
    }

    var saved = window.EXISTING_PROPERTIES || [];
    (saved.length ? saved : [{}]).forEach(addRow);
  });
})();
