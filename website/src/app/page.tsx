import { MotionRoot } from "@/components/MotionRoot";
import { GetStarted } from "@/components/sections/GetStarted";
import { Hero } from "@/components/sections/Hero";
import { HowItWorks } from "@/components/sections/HowItWorks";
import { SeeItInAction } from "@/components/sections/SeeItInAction";
import { WorksWithTools } from "@/components/sections/WorksWithTools";

export default function HomePage() {
  return (
    <main id="main">
      <MotionRoot />
      <Hero />
      <HowItWorks />
      <SeeItInAction />
      <WorksWithTools />
      <GetStarted />
    </main>
  );
}
