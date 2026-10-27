/**
 * Vocabulaire et mise en forme des alertes, partagés par le centre d'alertes
 * (vue administrateur) et le mur de veille. Deux copies de ces libellés se
 * seraient inévitablement désynchronisées : une alerte ne doit pas s'appeler
 * « File » sur un écran et « Saturation de file » sur l'autre.
 */

export const STATUS_META = {
  new: { label: "Nouvelle", color: "var(--os-red)" },
  acknowledged: { label: "Acquittée", color: "var(--os-amber)" },
  resolved: { label: "Résolue", color: "var(--os-green)" },
};

// Libellés en langage clair : c'est le type d'alerte tel qu'un exploitant le
// nomme, pas la clé technique du moteur de règles.
export const KIND_LABEL = {
  queue: "Saturation de file",
  crowd: "Attroupement",
  intrusion: "Intrusion",
  absence: "Poste vacant",
  staffing: "Sous-effectif",
  custom: "Alerte",
};
export const kindLabel = (kind) => KIND_LABEL[kind] || kind || "Alerte";

export const SEV_COLOR = {
  info: "var(--os-blue)",
  warning: "var(--os-amber)",
  critical: "var(--os-red)",
};
export const sevColor = (s) => SEV_COLOR[s] || "var(--os-red)";

// Verdict du tri — indépendant du statut (cf. models/alerts.py). `expired` dit
// que personne n'a tranché : il ne faut PAS le lire comme du travail accompli.
export const VERDICT_LABEL = {
  confirmed: "Confirmée",
  rejected: "Rejetée (faux positif)",
  expired: "Périmée sans traitement",
};
// `expired` en gris : personne n'a tranché. Lui donner une couleur de statut
// le ferait passer pour du travail accompli, ce qu'il n'est pas.
export const VERDICT_COLOR = {
  confirmed: "var(--os-green)",
  rejected: "var(--os-red)",
  expired: "var(--os-t4)",
};

// `reason` répète souvent `label` mot pour mot (« Saturation de file d'attente »
// sous « Saturation de file d'attente — FA (14 pers.) »). On ne l'affiche que
// s'il apporte autre chose.
export const distinctReason = (alert) => {
  const reason = (alert?.reason || "").trim();
  const label = (alert?.label || "").trim();
  if (!reason || !label) return reason || "";
  const norm = (t) => t.toLowerCase().replace(/\s+/g, " ");
  return norm(label).includes(norm(reason)) ? "" : reason;
};

/** URL affichable d'une capture (les chemins locaux passent par le proxy images). */
export const snap = (u) =>
  u ? (String(u).startsWith("http") ? u : `/api/images?path=${encodeURIComponent(u)}`) : null;

/** « Agence (Pays) », ou l'une des deux, ou rien — jamais de parenthèse vide. */
export const placeLabel = (alert) => {
  const site = (alert?.site || "").trim();
  const pays = (alert?.country || "").trim();
  if (site && pays) return `${site} · ${pays}`;
  return site || pays || "";
};

export function deliveryMeta(alert) {
  if (alert.notified_at) return { label: `Envoyée · ${alert.notified_channel || "canal inconnu"}`, color: "var(--os-green)" };
  if (alert.notify_next_retry_at) return { label: `Reprise prévue · essai ${Number(alert.notify_attempts || 0) + 1}`, color: "var(--os-amber)" };
  if (Number(alert.notify_attempts || 0) >= 5) return { label: "Non délivrée · tentatives épuisées", color: "var(--os-red)" };
  if (alert.notify_requested_channels) return { label: "En attente d’envoi", color: "var(--os-amber)" };
  return { label: "Aucune notification demandée", color: "var(--os-t4)" };
}

// L'exception de la librairie d'envoi s'affichait telle quelle à l'opérateur.
// On la traduit, en gardant le texte d'origine en infobulle pour le diagnostic.
export const deliveryError = (raw) => {
  const t = String(raw || "").trim();
  if (!t) return "Échec de l'envoi";
  // Le backend formule lui-même les causes courantes, et il en sait plus que nous
  // (il distingue « identifiants refusés » d'« identifiant non renseigné »). On ne
  // réécrit donc QUE ce qui ressemble encore à une erreur de librairie brute :
  // code SMTP, octets Python, trace, nom d'exception — ou le préfixe générique
  // « Échec envoi email : » dont le backend enrobe les exceptions non traitées.
  // Ses messages formulés, eux, ne portent jamais ce préfixe.
  const brut = /^Échec envoi email\s*:/.test(t)
    || /\(\d{3},|\bb'|Traceback|Errno|[A-Za-z]+Error\b/.test(t);
  if (!brut) return t;
  if (/timed out|timeout/i.test(t)) return "Serveur de messagerie injoignable (délai dépassé)";
  if (/authentication|auth|credential|password/i.test(t)) return "Identifiants du serveur de messagerie refusés";
  if (/name or service not known|getaddrinfo|dns/i.test(t)) return "Nom du serveur introuvable";
  if (/connection refused/i.test(t)) return "Connexion refusée par le serveur";
  if (/certificate|ssl|tls/i.test(t)) return "Échec de la négociation TLS";
  return "Échec de l'envoi";
};
