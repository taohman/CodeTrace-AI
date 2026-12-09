import React, { useState } from "react";
import { loginUser } from "../../services/authApi";

interface LoginFormProps {
  onLoginSuccess: (userId: number) => void;
}

export function LoginForm({ onLoginSuccess }: LoginFormProps) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  async function handleLoginSubmit(event: React.FormEvent) {
    event.preventDefault();
    setIsSubmitting(true);
    setErrorMessage(null);

    try {
      const authResult = await loginUser({ email, password });
      localStorage.setItem("access_token", authResult.accessToken);
      onLoginSuccess(authResult.user.id);
    } catch (err: any) {
      const detail = err?.response?.data?.detail || "Invalid email or password";
      setErrorMessage(detail);
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <form onSubmit={handleLoginSubmit} className="login-form">
      <h2>Sign In to ShopFlow</h2>
      {errorMessage && <div className="alert-error">{errorMessage}</div>}
      <input
        type="email"
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        placeholder="Email address"
        required
      />
      <input
        type="password"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        placeholder="Password"
        required
      />
      <button type="submit" disabled={isSubmitting}>
        {isSubmitting ? "Signing in..." : "Sign In"}
      </button>
    </form>
  );
}
