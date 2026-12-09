import axios from "axios";

export interface LoginCredentials {
  email: string;
  password: string;
}

export interface AuthResponse {
  accessToken: string;
  user: {
    id: number;
    email: string;
    fullName: string;
    role: string;
  };
}

export async function loginUser(credentials: LoginCredentials): Promise<AuthResponse> {
  const response = await axios.post<AuthResponse>("/api/auth/login", credentials);
  return response.data;
}

export async function logoutUser(): Promise<void> {
  await axios.post("/api/auth/logout");
  localStorage.removeItem("access_token");
}
