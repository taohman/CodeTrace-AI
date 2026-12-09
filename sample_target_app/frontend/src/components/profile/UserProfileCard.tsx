import React, { useEffect, useState } from "react";
import { getUserProfile, updateUserProfile, UserProfileDto } from "../../services/userApi";

export function UserProfileCard() {
  const [profile, setProfile] = useState<UserProfileDto | null>(null);
  const [fullNameInput, setFullNameInput] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    async function loadProfile() {
      try {
        const data = await getUserProfile();
        setProfile(data);
        setFullNameInput(data.fullName);
      } finally {
        setLoading(false);
      }
    }
    loadProfile();
  }, []);

  async function handleSaveName() {
    if (!profile) return;
    const updated = await updateUserProfile({ fullName: fullNameInput });
    setProfile(updated);
  }

  if (loading) return <div>Loading profile...</div>;
  if (!profile) return <div>No user session active.</div>;

  return (
    <section className="profile-card">
      <h3>{profile.fullName}</h3>
      <p>Email: {profile.email}</p>
      <p>Role: {profile.role}</p>
      <p>Completed Orders: {profile.totalOrders}</p>
      <div>
        <input value={fullNameInput} onChange={(e) => setFullNameInput(e.target.value)} />
        <button onClick={handleSaveName}>Update Profile</button>
      </div>
    </section>
  );
}
