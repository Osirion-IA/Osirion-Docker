"use client";

import { useState, useEffect } from "react";
import { useRouter, usePathname } from "next/navigation";
import { AuthContext } from "./AuthContext";
import AlertNotifier from "./AlertNotifier";
import { getSetting } from "../../lib/settings";
import { triggerRefresh } from "../../lib/fetchWithRefresh";
import { isAlertsOnly, ALERTS_HOME } from "./_osirion/nav";

const LAST_ACTIVITY_KEY = "osirion-session-last-activity";
const ACTIVITY_WRITE_INTERVAL_MS = 5000;

// Délai entre deux tentatives de reconnexion d'un poste de veille.
const VEILLE_RETRY_MS = 15000;

// Rôle lu dans le cookie non-httpOnly posé à la connexion. Indispensable AVANT
// la première réponse de /api/auth/me : sans lui, impossible de savoir qu'un
// échec concerne un écran mural qu'il faut faire patienter plutôt que
// déconnecter.
function roleFromCookie() {
  if (typeof document === "undefined") return null;
  const m = document.cookie.match(/(?:^|;\s*)os_role=([^;]*)/);
  return m ? decodeURIComponent(m[1]) : null;
}

// Lit le cookie non-httpOnly token_expires_at (timestamp ms)
function getTokenExpiry() {
  if (typeof document === "undefined") return null;
  const match = document.cookie.match(/(?:^|;\s*)token_expires_at=([^;]*)/);
  return match ? parseInt(match[1], 10) : null;
}

export default function AdminLayout({ children }) {
  const router = useRouter();
  const pathname = usePathname();
  const [user, setUser] = useState(null);
  const [checking, setChecking] = useState(true);
  const [reconnexion, setReconnexion] = useState(false);

  // Poste de veille : ramené sur son écran s'il atterrit ailleurs — URL tapée à
  // la main, signet, retour navigateur. Le backend refuse déjà les données hors
  // alertes à ce rôle ; cette redirection lui évite simplement des écrans vides.
  useEffect(() => {
    if (!user || !isAlertsOnly(user.role)) return;
    if (pathname !== ALERTS_HOME) router.replace(ALERTS_HOME);
  }, [user, pathname, router]);

  // Vérification initiale de session au montage
  useEffect(() => {
    let annule = false;
    let relance = null;

    // Poste de veille : on ne renvoie JAMAIS un écran mural sur la page de
    // connexion. Un backend redémarré (un déploiement suffit) ou une coupure
    // réseau de quelques secondes l'y envoyait, et personne n'est devant pour
    // ressaisir un mot de passe — la surveillance s'arrêtait jusqu'à ce que
    // quelqu'un le remarque. On réessaie indéfiniment à la place.
    const echec = () => {
      if (annule) return;
      if (isAlertsOnly(roleFromCookie())) {
        setReconnexion(true);
        relance = setTimeout(verifySession, VEILLE_RETRY_MS);
        return;
      }
      router.replace("/");
    };

    async function verifySession() {
      if (annule) return;
      try {
        let res = await fetch("/api/auth/me");

        if (res.status === 401) {
          const refresh = await fetch("/api/auth/refresh", { method: "POST" });
          if (!refresh.ok) { echec(); return; }
          res = await fetch("/api/auth/me");
        }

        if (!res.ok) { echec(); return; }

        const data = await res.json();
        if (annule) return;
        setReconnexion(false);
        setUser(data);
      } catch {
        echec();
      } finally {
        if (!annule) setChecking(false);
      }
    }

    verifySession();
    return () => { annule = true; if (relance) clearTimeout(relance); };
  }, [router]);

  // Refresh proactif : planifie un refresh silencieux 5 min avant expiration
  // Redémarre automatiquement après chaque refresh réussi pour rester en vie
  useEffect(() => {
    if (!user) return;

    let timer = null;

    async function doRefresh() {
      const res = await triggerRefresh();   // partagé avec fetchWithRefresh (anti-course rotation)
      if (res.ok) { scheduleNext(); return; }
      // Refresh KO : possible course (rotation / autre onglet) — vérifier la session
      // AVANT de déconnecter (le cookie a peut-être déjà été rafraîchi ailleurs).
      try {
        const me = await fetch("/api/auth/me");
        if (me.ok) { scheduleNext(); return; }
      } catch { /* */ }
      // Même principe que ci-dessus : un poste de veille patiente, il ne se
      // déconnecte pas. Son jeton de rafraîchissement dure dix ans et se
      // reconduit à chaque tour, donc un échec ici est forcément passager.
      if (isAlertsOnly(user?.role)) {
        timer = setTimeout(doRefresh, VEILLE_RETRY_MS);
        return;
      }
      router.replace("/");
    }

    function scheduleNext() {
      const expiresAt = getTokenExpiry();
      if (!expiresAt) return;

      // Rafraîchir 5 min avant l'expiration (300 000 ms)
      const delay = Math.max(0, expiresAt - Date.now() - 5 * 60 * 1000);
      timer = setTimeout(doRefresh, delay);
    }

    scheduleNext();

    return () => {
      if (timer) clearTimeout(timer);
    };
  }, [user, router]);

  // Déconnexion automatique après inactivité (paramètre Sécurité « Session (min) »).
  // L'activité est partagée entre les onglets : un onglet ancien et inactif ne
  // doit jamais effacer les cookies pendant qu'un autre onglet est utilisé.
  useEffect(() => {
    if (!user) return;
    // Poste de veille : JAMAIS de déconnexion pour inactivité. L'écran est
    // projeté en salle face à un agent qui le REGARDE sans y toucher — et c'est
    // exactement ce que ce minuteur prend pour de l'inactivité. S'y déclencher
    // ferait disparaître le mur d'alertes, donc la surveillance elle-même.
    // L'exemption « vidéo en lecture » plus bas ne couvre pas ce cas : le mur
    // n'affiche que des captures fixes, aucune balise <video>.
    if (isAlertsOnly(user.role)) return;

    let lastActivity = Date.now();
    let lastSharedWrite = 0;
    let loggingOut = false;

    const readSharedActivity = () => {
      try {
        const value = Number(window.localStorage.getItem(LAST_ACTIVITY_KEY));
        return Number.isFinite(value) ? value : 0;
      } catch { return 0; }
    };
    const markActivity = (force = false) => {
      const now = Date.now();
      lastActivity = now;
      if (!force && now - lastSharedWrite < ACTIVITY_WRITE_INTERVAL_MS) return;
      lastSharedWrite = now;
      try { window.localStorage.setItem(LAST_ACTIVITY_KEY, String(now)); } catch { /* */ }
    };
    const onActivity = () => markActivity();
    const onSharedActivity = (event) => {
      if (event.key !== LAST_ACTIVITY_KEY) return;
      const value = Number(event.newValue);
      if (Number.isFinite(value)) lastActivity = Math.max(lastActivity, value);
    };
    const events = ["mousemove", "mousedown", "keydown", "scroll", "touchstart", "click"];
    events.forEach((e) => window.addEventListener(e, onActivity, { passive: true }));
    window.addEventListener("storage", onSharedActivity);
    markActivity(true);

    // Délai RELU à chaque tick → une modification du paramètre « Session (min) »
    // s'applique À CHAUD (≤ 15 s), sans rechargement, et même depuis un autre
    // onglet (localStorage partagé). Aucune dépendance au cycle de vie du layout.
    // Une vidéo EN LECTURE compte comme une activité : sur une plateforme de
    // vidéosurveillance, regarder le mur de caméras (sans souris/clavier) n'est PAS
    // de l'inactivité — sinon on serait déconnecté en pleine surveillance.
    const isWatchingLive = () => {
      for (const v of document.querySelectorAll("video")) {
        if (!v.paused && !v.ended && v.readyState >= 2 && v.currentTime > 0) return true;
      }
      return false;
    };

    const checkId = setInterval(async () => {
      const raw = getSetting("sessionTimeout", 30);
      const minutes = Number.isFinite(Number(raw)) ? Number(raw) : 30;
      if (minutes <= 0) return;                                     // 0 = déconnexion auto désactivée
      if (isWatchingLive()) { markActivity(); return; }             // visionnage live = activité
      const effectiveActivity = Math.max(lastActivity, readSharedActivity());
      if (loggingOut || Date.now() - effectiveActivity < minutes * 60 * 1000) return;
      loggingOut = true;
      clearInterval(checkId);
      try { await fetch("/api/auth/logout", { method: "POST" }); } catch { /* */ }
      router.replace("/");
    }, 15000);

    return () => {
      events.forEach((e) => window.removeEventListener(e, onActivity));
      window.removeEventListener("storage", onSharedActivity);
      clearInterval(checkId);
    };
  }, [user, router]);

  // Redirection du poste de veille encore en vol : on NE REND PAS l'écran
  // demandé. L'effet de redirection ci-dessus s'exécute APRÈS le premier rendu,
  // si bien que le tableau de bord complet s'affichait pendant une seconde à un
  // rôle qui n'y a pas droit — et ses requêtes partaient pour revenir en 403.
  // Vaut pour toutes les entrées : URL tapée, signet, retour navigateur.
  const redirectionVeille = !!user && isAlertsOnly(user.role) && pathname !== ALERTS_HOME;

  if (checking || reconnexion || redirectionVeille) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-gray-50 dark:bg-gray-950">
        <p className="text-sm text-gray-500 dark:text-gray-400 animate-pulse">
          {reconnexion ? "Liaison interrompue — reconnexion automatique…"
            : checking ? "Vérification de la session..."
            : "Ouverture du poste de veille..."}
        </p>
      </div>
    );
  }

  return (
    <AuthContext.Provider value={user}>
      {children}
      {/* Notifications globales (toast + son) sur détection blacklist personne */}
      <AlertNotifier />
    </AuthContext.Provider>
  );
}
