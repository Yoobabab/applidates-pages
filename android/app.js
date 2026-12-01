// tikette.fr/android : « préviens-moi quand Tikette est sur Android ».
// L'adresse part dans la liste android_attente (supabase/android-attente.sql du dépôt AppliDates) ;
// un seul e-mail le jour de la sortie, puis la liste est effacée.
(function () {
  const sb = window.supabase.createClient('https://mmoyrhyimcalnztwpydi.supabase.co', 'sb_publishable_SSawNJhqUZUxxKpzIds7kQ_80hU2NSH',
    { auth: { persistSession: false, autoRefreshToken: false } });
  const $ = (id) => document.getElementById(id);
  const formulaire = $('formulaire'), champ = $('email'), bouton = $('envoyer'), message = $('message');
  // D'où vient la personne : tikette.fr/android/?s=fugue (lettres, chiffres et tirets seulement).
  const source = (new URLSearchParams(location.search).get('s') || '').toLowerCase().replace(/[^a-z0-9-]/g, '').slice(0, 30);
  const EMAIL = /^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$/;

  function merci() {
    $('bloc-formulaire').hidden = true;
    $('bloc-merci').hidden = false;
    $('bloc-merci').scrollIntoView({ block: 'center', behavior: 'smooth' });
  }

  formulaire.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (bouton.disabled) return;
    const email = champ.value.trim().toLowerCase();
    if (!EMAIL.test(email) || email.length > 200) {
      message.textContent = "Cette adresse n'a pas l'air juste. Vérifie-la.";
      champ.focus();
      return;
    }
    // Champ caché rempli = robot : on fait comme si c'était bon, sans rien enregistrer.
    if ($('site').value) { merci(); return; }
    bouton.disabled = true;
    bouton.textContent = "J'enregistre…";
    message.textContent = '';
    try {
      const { error } = await sb.rpc('android_attente_inscrire', { p_email: email, p_source: source });
      if (error) throw error;
      merci();
    } catch (err) {
      const texte = String((err && err.message) || '');
      message.textContent = /Trop de demandes|pas l'air juste/.test(texte) ? texte : "Ça n'a pas marché. Réessaie dans un instant.";
      bouton.disabled = false;
      bouton.textContent = 'Préviens-moi';
    }
  });
})();
