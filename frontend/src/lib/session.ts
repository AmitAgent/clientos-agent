import { cookies } from "next/headers";

import { api, ApiError, type UserRead } from "@/lib/api";
import { SESSION_COOKIE } from "@/lib/auth-constants";

/** Returns the signed-in user, or null if there is no valid session. */
export async function getSessionUser(): Promise<UserRead | null> {
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  if (!token) return null;
  try {
    return await api.me(token);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return null;
    throw err;
  }
}
