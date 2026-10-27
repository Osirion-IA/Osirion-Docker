import { NextResponse } from "next/server";

const ACCESS_TOKEN_TTL_MS = 30 * 60 * 1000; // 30 min, doit correspondre au backend
// Cookies "Secure" = envoyés uniquement en HTTPS. Pilotés par le mode :
//   • OSIRION_ENV=production  → Secure=true  (déploiement HTTPS)
//   • OSIRION_ENV=development → Secure=false (HTTP sur le LAN — sinon le navigateur
//     rejette les cookies et redirige au login sur tout poste sauf localhost).
// COOKIE_SECURE (true/false) force la valeur si besoin (ex. HTTP derrière un proxy TLS).
const IS_PROD = (process.env.OSIRION_ENV || "development").toLowerCase() === "production";
const COOKIE_SECURE =
  process.env.COOKIE_SECURE === "true" ? true :
  process.env.COOKIE_SECURE === "false" ? false :
  IS_PROD;

// Rôle porté par l'access token (le backend le place dans `token_data`). On le
// renvoie au client pour qu'il sache sur quel écran atterrir, sans aller-retour
// supplémentaire vers /auth/me.
//
// La signature n'est PAS vérifiée, et c'est voulu : le jeton vient d'être émis
// par notre backend dans cette même requête, et cette valeur ne sert qu'à
// choisir une page d'arrivée. Toute autorisation réelle reste contrôlée côté
// backend, qui lui vérifie la signature.
function roleFromToken(accessToken) {
  try {
    const payload = accessToken.split(".")[1];
    if (!payload) return null;
    const json = JSON.parse(Buffer.from(payload, "base64url").toString("utf8"));
    return typeof json.role === "string" ? json.role : null;
  } catch {
    return null;   // jeton illisible : le client retombera sur l'écran par défaut
  }
}


// Poste de veille : écran mural que personne ne reconnecte. Ses cookies doivent
// survivre à une fermeture du navigateur ou à un redémarrage de la machine —
// sans `maxAge`, ce sont des cookies de SESSION, perdus au premier reboot.
// Les autres rôles restent en cookies de session : c'est la bonne valeur par
// défaut pour un compte à privilèges sur un poste partagé.
const VEILLE_MAX_AGE = 3650 * 24 * 3600;
const estVeille = (role) => role === "alerts";

function setAuthCookies(res, accessToken, refreshToken) {
  const role = roleFromToken(accessToken);
  const duree = estVeille(role) ? { maxAge: VEILLE_MAX_AGE } : {};
  res.cookies.set("access_token", accessToken, {
    httpOnly: true,
    path: "/",
    sameSite: "strict",
    secure: COOKIE_SECURE,
    ...duree,
  });
  res.cookies.set("refresh_token", refreshToken, {
    httpOnly: true,
    path: "/",
    sameSite: "strict",
    secure: COOKIE_SECURE,
    ...duree,
  });
  // Lisible par JS : permet au layout de savoir qu'il s'agit d'un poste
  // de veille avant même la première réponse de /auth/me, donc de réessayer
  // au lieu de renvoyer un écran mural sur la page de connexion.
  res.cookies.set("os_role", role || "", {
    httpOnly: false,
    path: "/",
    sameSite: "strict",
    secure: COOKIE_SECURE,
    ...duree,
  });
  // Lisible par JS pour planifier le refresh proactif — ne contient que l'horodatage
  res.cookies.set("token_expires_at", String(Date.now() + ACCESS_TOKEN_TTL_MS), {
    httpOnly: false,
    path: "/",
    sameSite: "strict",
    secure: COOKIE_SECURE,
    ...duree,
  });
}

export async function POST(req) {
  try {
    const { email, password } = await req.json();
    const backendUrl = process.env.NEXT_PUBLIC_BASE_BACKEND_URL;

    const response = await fetch(`${backendUrl}/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    });

    const data = await response.json();
    if (!response.ok || !data.access_token || !data.refresh_token) {
      return NextResponse.json(
        { message: data?.message || "Identifiants incorrects." },
        { status: 401 }
      );
    }

    const res = NextResponse.json({ success: true, role: roleFromToken(data.access_token) });
    setAuthCookies(res, data.access_token, data.refresh_token);
    return res;
  } catch {
    return NextResponse.json({ message: "Erreur de connexion au serveur." }, { status: 500 });
  }
}
