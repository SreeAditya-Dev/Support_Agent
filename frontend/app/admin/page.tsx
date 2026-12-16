import { redirect } from "next/navigation";

/** `/admin` lands on the People screen until the Overview dashboard ships. */
export default function AdminIndexPage() {
  redirect("/admin/people");
}
