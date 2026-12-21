import { FaGithub } from "react-icons/fa";
import { Container } from "@/shared/ui/container";

export const AboutPage = () => {
  return (
    <div>
      <div className={"py-16 px-2 lg:px-0"}>
        <Container className={"max-w-4xl flex flex-col gap-2 items-center "}>
          <h3 className={"text-4xl mb-2 text-primary"}>About us</h3>
          <p className={"max-w-xl text-xl text-center text-muted-foreground"}>
            We believe fluency shouldn’t be a dream. At Dreaming, we’re building a better way to learn languages — and a
            community that proves it works.
          </p>
        </Container>
      </div>
      <div className="bg-secondary-background py-8 px-2">
        <Container className={"max-w-4xl flex flex-col gap-3 space-y-2 leading-relaxed lg:px-0 text-lg"}>
          <p>
            DreamingEnglish is a platform designed to help learners improve their English through comprehensible input.
            By focusing on engaging and understandable content, learners can gradually develop their listening skills
            and build a natural understanding of the language.
          </p>
          <p>
            The platform offers videos for different levels, allowing learners to immerse themselves in English at their
            own pace. An AI chat under each video helps clarify unfamiliar words and expressions when needed. Our goal
            is to make this effective and natural way of learning English accessible to everyone.
          </p>
          <p>DreamingEnglish is open source, so anyone can contribute. Ideas and suggestions are always welcome.</p>
          <ul>
            <li className={"flex items-center gap-1 flex-wrap"}>
              <FaGithub size={20} />
              Our repo:{" "}
              <a
                className={"text-primary hover:underline"}
                target={"_blank"}
                href="https://github.com/2Revol2/DreamingEnglish"
              >
                GitHub
              </a>
            </li>
          </ul>
          <p>Feel free to contribute and help improve this project!</p>
        </Container>
      </div>
      <div className="bg-gradient-to-b  from-secondary-background to-background h-16" />
    </div>
  );
};
