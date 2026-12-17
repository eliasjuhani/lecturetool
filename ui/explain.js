// A failed job's error, said in plain words with what to do about it. The raw text stays below it.

const RULES = [
  [/registered users|sign in|kirjautumis|cookie|403|unable to download webpage/i,
   "Panopto ei päästänyt sisään", "Kirjautuminen on vanhentunut. Paina ylhäältä Kirjaudu uudelleen ja kirjaudu avautuvassa ikkunassa: lataukset jatkuvat itsestään."],
  [/transcript is missing/i,
   "Litterointi puuttuu levyltä", "Litteroi luento uudelleen: se ladataan ja kuunnellaan uudestaan."],
  [/hylkäsi|rejected the key|AuthenticationError|invalid.{0,20}api.?key|\b401\b/i,
   "API-avain hylättiin", "Tallenna toimiva avain Asetuksissa. Jono jatkuu itsestään, kun avain kelpaa."],
  [/ei ole kirjautunut|run \/login|signed in|logged in/i,
   "Claude Code ei ole kirjautunut", "Avaa PowerShell, aja  claude  ja kirjaudu. Paina sitten Yritä uudelleen."],
  [/insufficient balance|insufficient_quota|credit balance|saldo/i,
   "Saldo loppui", "Lisää saldoa palveluntarjoajan sivuilla ja paina Yritä uudelleen."],
  [/rate limit|usage limit|too many requests|\b429\b|overloaded|käyttöraja/i,
   "Käyttöraja täynnä", "Jono yrittää itsestään myöhemmin. Kirjoita nyt yrittää heti."],
  [/no complete json|not valid json|cut off|ran out of room|katkesi/i,
   "Mallin vastaus katkesi tai oli rikki", "Yritä uudelleen. Katkennut vastaus yritetään automaattisesti isommalla rajalla."],
  [/ffmpeg|No such file or directory/i,
   "Tiedostoa tai ohjelmaa ei löytynyt", "Tarkista, että setup.ps1 on ajettu (ffmpeg asennettuna) ja yritä uudelleen."],
  [/cuda|cudnn|cublas|out of memory/i,
   "Näytönohjain ei toiminut", "Aja  .\\.venv\\Scripts\\python transcribe.py --check . Muistin loppuessa sulje muut GPU:ta käyttävät ohjelmat."],
  [/claude code is not installed|not installed/i,
   "Claude Code puuttuu", "Asenna PowerShellissä:  irm https://claude.ai/install.ps1 | iex"],
  [/nothing known about|write some lectures first/i,
   "Kurssista ei tiedetä vielä mitään", "Kirjoita ensin kurssin luentoja: kertaussivu kootaan niiden kurssitiedosta."],
  [/none of its lectures is in the library|has no välitentti/i,
   "Välitentin luennot puuttuvat", "Avaa kurssi, valitse välitentin Muokkaa ja valitse sen luennot uudelleen."],
];

export function explain(error) {
  const text = String(error || "");
  for (const [re, title, fix] of RULES) if (re.test(text)) return { title, fix };
  return { title: "Työ epäonnistui", fix: "Katso loki alta. Yritä uudelleen, kun syy on korjattu." };
}
