// Logo OSIRION — l'« œil lumineux » (illustration sur fond noir), servi depuis
// public/brand/ (dans le dépôt : aucun appel réseau à l'exécution).
//
// L'illustration d'origine est une image opaque, faite pour un fond sombre, et
// le mot « Osirion » y est illisible (presque noir sur noir). D'où deux
// déclinaisons, et le NOM TOUJOURS RENDU EN TEXTE (police de l'interface) :
//
//   • osirion-mark.png — vignette carrée centrée sur la lentille, sur son fond
//     noir d'origine, coins arrondis : se pose sur N'IMPORTE QUEL fond, comme une
//     icône d'application (barre latérale blanche, en-têtes, favicon).
//   • osirion-eye.png  — l'œil et son halo, le noir converti en transparence :
//     pour fonds SOMBRES uniquement (sur du blanc, le halo deviendrait un voile
//     terne). Sert à l'écran de connexion.
//
//   OsMark        la vignette seule
//   OsLogo        vignette + « Osirion », côte à côte (sidebar, en-têtes)
//   OsLogoStacked l'œil lumineux + « Osirion » dessous (écran de connexion)
//
// Balises <img> natives, PAS next/image : l'optimiseur de Next 15 exige `sharp`,
// absent du projet, et son installation ferait dépendre le build du réseau — or
// l'image Docker doit se construire HORS-LIGNE (cf. app/fonts.js).

const MARK_SRC = "/brand/osirion-mark.png";
const EYE_SRC = "/brand/osirion-eye.png";
const EYE_RATIO = 580 / 314;   // ≈ 1.847

// Couleur du nom selon le fond sur lequel le logo est posé.
const NAME_COLOR = { light: "var(--os-brand-black)", dark: "#ffffff" };

/** La vignette seule (carrée, coins arrondis). `size` = côté en px. */
export function OsMark({ size = 28, className = "" }) {
  return (
    <img src={MARK_SRC} alt="Osirion" width={size} height={size} className={className}
      style={{ width: size, height: size, borderRadius: Math.round(size * 0.24) }} />
  );
}

/**
 * Vignette + nom « Osirion », côte à côte.
 * `on`     : fond ("dark" | "light") — ne change que la couleur du nom.
 * `height` : côté de la vignette en px ; le nom est proportionné dessus.
 */
export default function OsLogo({ height = 22, on = "dark", className = "" }) {
  return (
    <span className={`inline-flex items-center gap-2.5 ${className}`}>
      <img src={MARK_SRC} alt="" aria-hidden="true" width={height} height={height}
        style={{ width: height, height, borderRadius: Math.round(height * 0.24) }} />
      <span className="font-bold tracking-tight leading-none"
        style={{ fontSize: Math.round(height * 0.66), color: NAME_COLOR[on] }}>
        Osirion
      </span>
    </span>
  );
}

/**
 * L'œil lumineux, nom dessous — POUR FOND SOMBRE (le halo est détouré par la
 * lumière). `height` = hauteur de l'œil en px.
 */
export function OsLogoStacked({ height = 160, className = "" }) {
  const width = Math.round(height * EYE_RATIO);
  return (
    <span className={`inline-flex flex-col items-center ${className}`}>
      <img src={EYE_SRC} alt="" aria-hidden="true" width={width} height={height}
        style={{ width, height }} />
      <span className="font-bold tracking-tight leading-none text-white"
        style={{ fontSize: Math.round(height * 0.24), marginTop: Math.round(height * 0.02) }}>
        Osirion
      </span>
    </span>
  );
}
