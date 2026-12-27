import Link from "next/link";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <div className="mx-auto grid w-full max-w-xl gap-4 px-4 py-12">
      <h1 className="text-3xl">There is no page at this address</h1>
      <p>Check the address, or start from your list of flights.</p>
      <Button asChild className="justify-self-start"><Link href="/flights">Your flights</Link></Button>
    </div>
  );
}
