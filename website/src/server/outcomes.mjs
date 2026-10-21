export const OUTCOMES = {
  saved_mail:
    "You are on the list. We sent a confirmation link. Open it within two days.",
  saved_no_mail:
    "You are on the list. This server is not sending email, so we did not send a confirmation. A person will review your request.",
  saved_mail_failed:
    "You are on the list. The confirmation email did not send. A person can still review your request.",
  saved_review: "You are on the list. A person will review your request.",
  duplicate:
    "We already have a request for this email, so we did not add a second one.",
  rate_limited: "Too many attempts. Please wait a bit and try again.",
  invalid: "Please fix the highlighted fields.",
  too_large: "That form is too large.",
  bad_origin: "The form could not be sent from that page.",
  bad_csrf: "The form expired. Refresh the page and try again.",
  contact_saved: "We got your message. We will read it.",
  contact_failed: "We could not save your message. Please try again in a little while.",
  invalid_login: "That email and password did not match.",
  unauthorized: "You need to sign in.",
  generic_error: "Something went wrong. Please try again in a little while.",
  updated: "Saved.",
  verified: "Your email is confirmed. A person will review your request.",
  bad_token: "That confirmation link is not valid.",
  expired: "That confirmation link has expired. Send the form again.",
  db_error: "We could not reach the site database. Please try again in a little while.",
  config_error: "This server is missing its configuration. Please try again later.",
};

export function outcomeMessage(code) {
  return OUTCOMES[code] || OUTCOMES.generic_error;
}
