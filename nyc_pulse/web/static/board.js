// Show the new station as soon as one is picked from the list. (Kept in a
// file instead of an onchange="" attribute: our Content-Security-Policy only
// runs scripts from our own files.)
document.getElementById("station").addEventListener("change", (event) => event.target.form.submit());
