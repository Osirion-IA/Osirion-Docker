// Déconnexion volontaire, partagée par le menu utilisateur et le poste de veille.
// La route serveur révoque la session et efface les cookies ; on retourne ensuite
// à l'écran de connexion par une navigation complète (aucun état React conservé).
export async function logout() {
  try {
    await fetch("/api/auth/logout", { method: "POST" });
  } catch { /* déconnexion best-effort : on quitte quand même la session */ }
  window.location.href = "/";
}
