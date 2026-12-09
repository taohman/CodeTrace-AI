import axios from "axios";

export interface UserProfileDto {
  id: number;
  email: string;
  fullName: string;
  role: string;
  isActive: boolean;
  totalOrders: number;
  lastLoginAt: string | null;
}

export interface UpdateProfilePayload {
  fullName: string;
}

export async function getUserProfile(): Promise<UserProfileDto> {
  const token = localStorage.getItem("access_token");
  const response = await fetch("/api/users/profile", {
    method: "GET",
    headers: {
      Authorization: `Bearer ${token ?? ""}`,
    },
  });
  if (!response.ok) {
    throw new Error("Failed to load user profile");
  }
  return response.json();
}

export async function updateUserProfile(payload: UpdateProfilePayload): Promise<UserProfileDto> {
  const response = await axios.put<UserProfileDto>("/api/users/profile", payload);
  return response.data;
}
