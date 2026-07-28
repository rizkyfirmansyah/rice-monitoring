import React, { useState, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { Eye, EyeOff } from "lucide-react";
import { isLoggedIn, setLoggedIn, loginWithCredentials } from "../utils/auth";
import "./LoginPage.css";
import loginBg from "../assets/login-bg.png";

const LoginPage = () => {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [rememberMe, setRememberMe] = useState(true);
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [windAnimating, setWindAnimating] = useState(false);
  const [fadingOut, setFadingOut] = useState(false);
  const [showForgotModal, setShowForgotModal] = useState(false);
  const navigate = useNavigate();

  useEffect(() => {
    if (isLoggedIn()) {
      navigate("/config", { replace: true });
    }
  }, [navigate]);

  const handleLogin = async (e) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);

    try {
      const result = await loginWithCredentials(username, password);
      const user = result?.user || null;
      setLoggedIn(user?.username || username, rememberMe, user);
      setFadingOut(true);
      setTimeout(() => {
        navigate("/config", { replace: true });
      }, 600);
    } catch (err) {
      setError(err?.message || "Invalid username or password");
      setWindAnimating(true);
      setTimeout(() => setWindAnimating(false), 1200);
    } finally {
      setSubmitting(false);
    }
  };

  const disabled = fadingOut || submitting;

  return (
    <div className={`login-page ${fadingOut ? "login-page-fade" : ""} ${windAnimating ? "login-page-wind" : ""}`}>
      <div className="login-bg">
        <img src={loginBg} alt="Rice terraces" className="login-image" />
      </div>

      <div className={`login-card ${windAnimating ? "login-card-wind" : ""}`}>
        <div className="login-card-inner">
          <h1 className="login-title">Rice Monitoring</h1>
          <p className="login-subtitle">Sign in to continue</p>

          <form onSubmit={handleLogin} className="login-form">
            <div className="form-group">
              <label htmlFor="username">Username</label>
              <input
                type="text"
                id="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="Enter your username"
                autoComplete="username"
                required
                disabled={disabled}
              />
            </div>
            <div className="form-group">
              <label htmlFor="password">Password</label>
              <div className="password-input-wrap">
                <input
                  type={showPassword ? "text" : "password"}
                  id="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  placeholder="Enter your password"
                  autoComplete="current-password"
                  required
                  disabled={disabled}
                />
                <button
                  type="button"
                  className="password-toggle"
                  onClick={() => setShowPassword((prev) => !prev)}
                  disabled={disabled}
                  aria-label={showPassword ? "Hide password" : "Show password"}
                  aria-pressed={showPassword}
                >
                  {showPassword ? <EyeOff size={18} strokeWidth={2} /> : <Eye size={18} strokeWidth={2} />}
                </button>
              </div>
            </div>

            <div className="login-options">
              <label className="remember-me">
                <input
                  type="checkbox"
                  checked={rememberMe}
                  onChange={(e) => setRememberMe(e.target.checked)}
                  disabled={disabled}
                />
                <span>Remember me (30 days)</span>
              </label>
              <button
                type="button"
                className="forgot-link"
                onClick={() => setShowForgotModal(true)}
                disabled={disabled}
              >
                Forgot password?
              </button>
            </div>

            {error && <p className="login-error">{error}</p>}

            <button type="submit" className="login-button" disabled={disabled}>
              {submitting ? "Signing in…" : "Sign in"}
            </button>
          </form>
        </div>
      </div>

      {showForgotModal && (
        <div className="forgot-modal-overlay" onClick={() => setShowForgotModal(false)}>
          <div className="forgot-modal" onClick={(e) => e.stopPropagation()}>
            <h3>Forgot password?</h3>
            <p>
              To reset your password, please contact your system administrator or refer to your deployment documentation.
            </p>
            <button type="button" className="btn-close-modal" onClick={() => setShowForgotModal(false)}>
              Close
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default LoginPage;
