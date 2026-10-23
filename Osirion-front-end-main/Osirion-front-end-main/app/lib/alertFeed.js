"use client";

/**
 * Sonde PARTAGÉE de la file d'alertes non traitées.
 *
 * Pourquoi un module et pas un hook par écran. Deux consommateurs ont besoin du
 * même signal : le son/toast global (AlertNotifier, monté dans le layout) et le
 * mur de veille. Chacun avec sa propre boucle, c'était deux requêtes toutes les
 * dix secondes et DEUX bips pour une seule alerte. Ici une seule boucle tourne,
 * quel que soit le nombre d'abonnés, et chaque alerte n'est annoncée qu'une fois.
 *
 * Détection de nouveauté. Les identifiants d'alerte sont attribués par la base,
 * donc strictement croissants : une alerte est nouvelle si son id dépasse le plus
 * grand déjà vu. Un simple entier suffit — pas d'ensemble d'ids qui grossit sans
 * fin au fil des heures sur un écran de veille qui ne se recharge jamais.
 *
 * Le premier tour n'annonce RIEN : il ne fait qu'établir le repère. Sans cela,
 * ouvrir la page sur un arriéré de 400 alertes déclencherait 400 bips.
 */
import { fetchWithRefresh } from "./fetchWithRefresh";

const POLL_MS = 10000;
// Fenêtre interrogée. L'écran de veille n'affiche de toute façon qu'une page de
// cartes ; au-delà, c'est l'arriéré, dont s'occupe la péremption côté serveur.
const WINDOW = 60;

const subscribers = new Set();
let timer = null;
let maxId = null;        // null = repère pas encore établi (premier tour)
let inFlight = false;
let last = { list: [], fresh: [], signature: "" };

const signatureOf = (list) => list.map((a) => `${a.id}:${a.status}`).join(",");

async function tick() {
  if (inFlight) return;          // un tour lent ne doit pas en empiler un autre
  inFlight = true;
  try {
    const res = await fetchWithRefresh(`/api/alerts?status=new&limit=${WINDOW}`);
    if (!res || !res.ok) return;
    const data = await res.json();
    const list = Array.isArray(data) ? data : data.alerts || [];
    const premier = maxId === null;
    const fresh = premier ? [] : list.filter((a) => a?.id != null && a.id > maxId);
    for (const a of list) {
      if (a?.id != null && (maxId === null || a.id > maxId)) maxId = a.id;
    }
    if (maxId === null) maxId = 0;   // file vide au démarrage : repère quand même posé
    last = { list, fresh, signature: signatureOf(list) };
    for (const fn of subscribers) {
      // Un abonné qui lève ne doit pas priver les autres du signal.
      try { fn({ ...last, first: premier }); } catch { /* abonné fautif : ignoré */ }
    }
  } catch {
    /* backend injoignable : on retente au tour suivant, sans bruit */
  } finally {
    inFlight = false;
  }
}

/** Force un tour immédiat (après une action de l'opérateur, pour resynchroniser). */
export function refreshAlertFeed() {
  return tick();
}

/** Dernier état connu, pour un abonné qui arrive après le premier tour. */
export function lastAlertFeed() {
  return { ...last, first: maxId === null };
}

/**
 * S'abonne au flux. Renvoie la fonction de désabonnement. La boucle démarre au
 * premier abonné et s'arrête au dernier — un écran démonté ne laisse rien tourner.
 */
export function subscribeAlertFeed(cb) {
  subscribers.add(cb);
  if (timer === null) {
    timer = setInterval(tick, POLL_MS);
    tick();
  }
  return () => {
    subscribers.delete(cb);
    if (subscribers.size === 0 && timer !== null) {
      clearInterval(timer);
      timer = null;
    }
  };
}
