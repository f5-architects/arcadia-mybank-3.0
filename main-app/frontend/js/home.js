/**
 * home.js – Login form logic for the Arcadia Finance home page
 */

document.addEventListener("DOMContentLoaded", () => {
  const form      = document.getElementById("login-form");
  const btnText   = document.getElementById("login-btn-text");
  const btnSpinner= document.getElementById("login-btn-spinner");
  const errorBox  = document.getElementById("login-error");

  // State toggle controls
  const formTitle     = document.getElementById("form-title");
  const toggleLink    = document.getElementById("toggle-mode-link");
  const toggleText    = document.getElementById("toggle-mode-text");
  const signupFields  = document.getElementById("signup-fields"); // Wrapper container for extra fields

  let isSignupMode    = false;

  // If a JWT token exists, verify it is still valid and redirect to dashboard.
  // Skipping the call entirely when no token is present avoids a pointless 401.
  if (localStorage.getItem("arcadia_jwt")) {
    API.me().then(() => { window.location.href = "/dashboard.html"; }).catch(() => {});
  }

  // Toggle UI Layout between Login and Signup modes
  function toggleFormMode() {
    isSignupMode = !isSignupMode;
    errorBox.classList.add("hidden");
    form.reset();

    if (isSignupMode) {
      formTitle.textContent = "Create Account";
      btnText.textContent = "Sign Up";
      toggleText.textContent = "Already have an account? ";
      toggleLink.textContent = "Sign In";
      signupFields.classList.remove("hidden");
      // Make extra fields required in signup mode
      signupFields.querySelectorAll("input").forEach(input => input.required = true);
    } else {
      formTitle.textContent = "Sign In to Arcadia";
      btnText.textContent = "Sign In";
      toggleText.textContent = "Don't have an account? ";
      toggleLink.textContent = "Create one";
      signupFields.classList.add("hidden");
      // Remove required check when toggling back to login
      signupFields.querySelectorAll("input").forEach(input => input.required = false);
    }
  }

  // Listen to the mode switch event
  if (toggleLink) {
    toggleLink.addEventListener("click", (e) => {
      e.preventDefault();
      toggleFormMode();
    });
  }

  function setLoading(on) {
    if (isSignupMode) {
      btnText.textContent = on ? "Creating account…" : "Sign Up";
    } else {
      btnText.textContent = on ? "Signing in…" : "Sign In";
    }
    btnSpinner.classList.toggle("hidden", !on);
    form.querySelector("button[type=submit]").disabled = on;
  }

  function showError(msg) {
    errorBox.textContent = msg;
    errorBox.classList.remove("hidden");
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    errorBox.classList.add("hidden");
    const username = document.getElementById("username").value.trim();
    const password = document.getElementById("password").value;

    if (!username || !password) { showError("Please enter your username and password."); return; }

    setLoading(true);
    try {
      if (isSignupMode) {
        // Collect additional registration fields
        const firstName = document.getElementById("first_name").value.trim();
        const lastName  = document.getElementById("last_name").value.trim();
        const email     = document.getElementById("email").value.trim();
        const phone     = document.getElementById("phone").value.trim();

        // Register the new user
        await API.signup(username, firstName, lastName, phone, email, password);

        // Auto-login the user immediately after successful registration
        const loggedInUser = await API.login(username, password);
        sessionStorage.setItem("arcadia_user", JSON.stringify(loggedInUser));
        window.location.href = "/dashboard.html";

      } else {
        // Normal Sign In
        const loggedInUser = await API.login(username, password);
        sessionStorage.setItem("arcadia_user", JSON.stringify(loggedInUser));
        window.location.href = "/dashboard.html";
      }
    } catch (err) {
      // Safely parse raw SQL or backend error details for demo evaluation
      const msg = err?.data?.error || err?.data?.sql || "An unexpected error occurred.";
      showError(msg);
    } finally {
      setLoading(false);
    }
  });

  // Demo user quick-fill (only applicable in Sign In mode)
  document.querySelectorAll(".demo-user-btn").forEach(btn => {
    btn.addEventListener("click", () => {
      document.getElementById("username").value = btn.dataset.user;
      document.getElementById("password").value = btn.dataset.pass;
    });
  });
});
