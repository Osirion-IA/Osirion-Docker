import { NextResponse } from "next/server";

// Déconnexion : révoque la session côté backend, puis efface les cookies.
// Appelée par le menu utilisateur, le bouton du poste de veille et la
// déconnexion automatique après inactivité (paramètre Sécurité « Session (min) »).
//
// La révocation compte surtout pour le poste de veille : ses cookies durent dix
// ans (cf. api/login), et le jeton de rafraîchissement resterait sinon valable
// en base jusqu'à son expiration. Elle est best-effort : si le backend ne répond
// pas, ou si le jeton d'accès a déjà expiré, on efface quand même les cookies —
// l'utilisateur qui demande à sortir doit sortir.
const COOKIES = [
  "access_token",
  "refresh_token",
  "token_expires_at",
  // Rôle lu par le layout AVANT /api/auth/me. Laissé à « alerts » après la
  // déconnexion d'un poste de veille, il ferait patienter un écran sans session
  // au lieu de le renvoyer vers la connexion.
  "os_role",
];

export async function POST(req) {
  const accessToken = req.cookies.get("access_token")?.value;
  const refreshToken = req.cookies.get("refresh_token")?.value;
  const backendUrl = process.env.NEXT_PUBLIC_BASE_BACKEND_URL;

  if (accessToken && refreshToken && backendUrl) {
    try {
      await fetch(`${backendUrl}/auth/logout`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({ refresh_token: refreshToken }),
        signal: AbortSignal.timeout(3000),
      });
    } catch { /* révocation best-effort */ }
  }

  const res = NextResponse.json({ success: true });
  for (const name of COOKIES) {
    res.cookies.set(name, "", {
      path: "/",
      maxAge: 0,
      sameSite: "strict",
      secure: process.env.NODE_ENV === "production",
    });
  }
  return res;
}
