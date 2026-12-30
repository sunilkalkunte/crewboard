// A page kept by the back button may be out of date or show a signed-out person's name.
window.addEventListener("pageshow", (event) => {
  if (event.persisted) location.reload();
});

const form = document.getElementById("sign-in");
if (form) {
  const field = form.elements.token;
  const button = form.querySelector("button");
  const update = () => { button.disabled = !field.value; };
  field.addEventListener("input", () => {
    document.querySelector(".message")?.remove();
    field.setAttribute("aria-invalid", "false");
    update();
  });
  // Fires once the values are collected, so disabling the field does not drop the token.
  form.addEventListener("formdata", () => {
    field.disabled = button.disabled = true;
    button.textContent = "Signing in…";
  });
  update();
}
