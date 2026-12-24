import { RecordPage } from "./RecordPage";

/** Where a visitor asks for an answer to be taken down. `isPublic`: anyone can read what is written there. */
type Contact = { label: string; href: string; isPublic: boolean };

// To be filled in before the site opens to everyone. While it is null the page leaves its section on taking answers
// down out, rather than promise a way to ask that is not there.
const TAKEDOWN_CONTACT: Contact | null = null;

// What the site keeps about a visit and who else receives it, in plain words (decisions Q16 and Q55).
export function PrivacyPage({ contact = TAKEDOWN_CONTACT }: { contact?: Contact | null }) {
  return (
    <RecordPage title="Privacy" intro="What the site records when you ask a question or search through MCP, who else receives it, and which answers it shows to everyone.">
      <h2>Questions and searches</h2>
      <p>
        To improve the service, the site logs questions, answers, feedback, timings and cost. For calls to its MCP server
        it logs which tool was called, the outcome, the time taken, the cost and an anonymous caller ID, but not the
        search text.
      </p>
      <h2>OpenAI and Cohere</h2>
      <p>
        The site sends your question, and your reply if the assistant asks you for a detail, to two companies: OpenAI,
        whose model writes the answer, and Cohere, which ranks the passages found for it. If you say why an answer is
        wrong, that goes to OpenAI. The text of a search through MCP goes to both.
      </p>
      <p>
        The site first removes any email address, phone number or similar identifier that it recognises. It sends neither
        company your visitor ID or your IP address.
      </p>
      <h2>Visitor IDs</h2>
      <p>
        The site keeps no account and no IP address. It keeps an anonymous visitor ID derived from a keyed hash of the
        address, stored with each question, each piece of feedback and each MCP call. The site uses it to apply its daily
        limits and to count visitors and how many come back. It also links the questions that come from one address.
      </p>
      <h2>Retention</h2>
      <p>
        These records are kept for 90 days, then reduced to counts only, without the IDs. Daily backups are deleted after a
        further 7 days. An answer that cites its sources stays up after that with its question, whether or not it is
        listed in Shared Research, so that its link keeps working.
      </p>
      <h2>Shared answers</h2>
      <p>
        A question that gets a cited answer is added to Shared Research with that answer, for anyone to read, and so is
        your reply if the assistant asked you for a detail. This happens by itself, without anyone pressing a share button.
      </p>
      <p>
        A question is left off the list if it is outside what the site covers, or if the site removed an email address, a phone
        number or a similar identifier from it. The site does not recognise every personal detail, a name for example, so
        leave them out of your question.
      </p>
      {contact && (
        <>
          <h2 id="taking-an-answer-down">Taking an answer down</h2>
          <p>
            To ask for an answer to be taken down, write to <a href={contact.href}>{contact.label}</a> with the address of
            the answer’s page, which has /answers/ in it. It is then taken off the list and its link stops working. The
            question and answer are deleted from the site’s records once they are 90 days old.
            {contact.isPublic && " Anyone can read what you write there, so do not repeat the personal detail."}
          </p>
        </>
      )}
    </RecordPage>
  );
}
