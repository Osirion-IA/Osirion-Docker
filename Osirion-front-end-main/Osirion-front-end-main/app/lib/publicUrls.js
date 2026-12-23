/**
 * URL publiques des services accédés DIRECTEMENT par le navigateur
 * (hors proxy /api same-origin) :
 *   • Core   (Socket.IO + endpoints /api/* du moteur) — port 5000
 *   • MediaMTX (vidéo WebRTC / WHEP)                  — port 8889
 *
 * Problème résolu : ces services écoutent sur des ports distincts du frontend.
 * Si on code "localhost" en dur, un poste distant du réseau tape SON PROPRE
 * localhost → la vidéo et l'overlay temps réel échouent. On dérive donc l'hôte
 * du navigateur courant (window.location.hostname) → ça marche depuis n'importe
 * quel poste du LAN, sans reconfiguration.
 *
 * Deux modes d'accès, détectés depuis l'URL de la page :
 *   • DIRECT (LAN / dev) : page servie sur un port explicite (ex. :3000) → chaque
 *     service est joint sur son propre port, sur le même hôte.
 *   • PASSERELLE (serveur derrière un reverse-proxy, ex. https://osirion.qwipercloud.com) :
 *     page servie sur le port par défaut → tout passe par la MÊME origine, sous un
 *     préfixe de chemin que le proxy retire : /core → Core, /webrtc → MediaMTX.
 *     Indispensable derrière Cloudflare, qui ne relaie ni le 5000 ni le 8889, et
 *     en HTTPS, où un appel vers http://hôte:5000 serait bloqué (contenu mixte).
 *
 * Ordre de résolution :
 *   1. NEXT_PUBLIC_* explicite ET non-localhost → respectée (override multi-hôtes).
 *   2. Navigateur → mode passerelle ou direct, selon le port de la page.
 *   3. SSR / repli → localhost (jamais servi tel quel à un navigateur distant).
 */

function isLocalHostUrl(url) {
  return !url || /\/\/(localhost|127\.0\.0\.1)(:|\/|$)/.test(url);
}

const IN_BROWSER = typeof window !== "undefined" && !!window.location?.hostname;

// Port vide = port par défaut du protocole (80/443) : la page est servie par le
// reverse-proxy du serveur, pas directement par Next.js.
const BEHIND_GATEWAY = IN_BROWSER && window.location.port === "";

function serviceUrl(envValue, port, gatewayPrefix) {
  // 1. Override explicite (déploiement dédié).
  if (!isLocalHostUrl(envValue)) return envValue;
  if (IN_BROWSER) {
    const { protocol, hostname, origin } = window.location;
    // 2a. Passerelle : même origine, sous le préfixe du service.
    if (BEHIND_GATEWAY) return `${origin}${gatewayPrefix}`;
    // 2b. Direct : hôte courant + port du service.
    return `${protocol}//${hostname}:${port}`;
  }
  // 3. SSR / repli (non utilisé côté navigateur distant).
  return `http://localhost:${port}`;
}

export const CORE_URL = serviceUrl(process.env.NEXT_PUBLIC_CORE_URL, 5000, "/core");
export const MEDIAMTX_URL = serviceUrl(process.env.NEXT_PUBLIC_MEDIAMTX_URL, 8889, "/webrtc");

// Socket.IO : le chemin d'une URL passée à io() est pris pour un NAMESPACE, pas
// pour un chemin HTTP. En mode passerelle on donne donc l'origine seule, et le
// chemin HTTP à part (option `path`) : /core/socket.io, que le proxy ramène au
// /socket.io du Core. Toujours passer SOCKET_OPTIONS à io().
const SOCKET_VIA_GATEWAY = BEHIND_GATEWAY && isLocalHostUrl(process.env.NEXT_PUBLIC_SOCKET_URL);
export const SOCKET_URL = SOCKET_VIA_GATEWAY
  ? window.location.origin
  : serviceUrl(process.env.NEXT_PUBLIC_SOCKET_URL, 5000, "");
export const SOCKET_OPTIONS = {
  withCredentials: true,
  path: SOCKET_VIA_GATEWAY ? "/core/socket.io" : "/socket.io",
};
