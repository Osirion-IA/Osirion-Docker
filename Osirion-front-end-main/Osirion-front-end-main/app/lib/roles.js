/**
 * Primitives de rôle, isolées de la navigation.
 *
 * Elles vivaient dans `_osirion/nav.js`, qui importe une vingtaine d'icônes et
 * tout l'arbre des sections. La page de CONNEXION a besoin de savoir où envoyer
 * l'utilisateur selon son rôle : lui faire importer nav.js chargerait ce bagage
 * sur un écran qui n'a pas de navigation. D'où ce module, sans dépendance.
 */

/** Rôle confiné au seul flux d'alertes (poste de veille). */
export const ALERTS_ONLY_ROLE = "alerts";

/** Écran unique de ce rôle — et sa page d'arrivée après connexion. */
export const ALERTS_HOME = "/Osirion/admin/alerts";

/** Écran d'arrivée par défaut des autres rôles. */
export const DEFAULT_HOME = "/Osirion/admin/cockpit";

/** Vrai si ce rôle est confiné au seul écran d'alertes. */
export const isAlertsOnly = (role) => role === ALERTS_ONLY_ROLE;

/** Page d'arrivée après connexion, selon le rôle. */
export const homeForRole = (role) => (isAlertsOnly(role) ? ALERTS_HOME : DEFAULT_HOME);
