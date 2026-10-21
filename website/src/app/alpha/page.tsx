import { redirect } from "next/navigation";

export default function AlphaRedirect() {
  redirect("/beta");
}
