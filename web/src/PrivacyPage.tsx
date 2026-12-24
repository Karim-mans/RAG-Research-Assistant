import { RecordPage } from "./RecordPage";
import { REPOSITORY } from "./repository";

// What the site keeps about a visit and who else receives it, in plain words (decisions Q16 and Q55).
export function PrivacyPage() {
  return (
    <RecordPage title="Privacy" intro="What the site records when you ask a question or search through MCP, who else receives it, and which answers it shows to everyone.">
      <h2>Questions and searches</h2>
      <p>
        To improve the service, the site logs questions, answers, feedback, timings and cost. For calls to its MCP server
        it logs which tool was called, the outcome, the time taken, the cost and an anonymous caller ID, but not the
        search text.
      </p>
      <p>
        A question is also logged when the site turns it away, because a daily limit was reached or because it does not
        answer questions of that kind.
      </p>
      <p>The site runs on Amazon Web Services (AWS) in Sweden, where these records and their daily backups are kept.</p>
      <h2>OpenAI and Cohere</h2>
      <p>
        The site sends your question, and your reply if the assistant asks you for a detail, to two companies: OpenAI,
        whose model writes the answer, and Cohere, which ranks the passages found for it. If you say why an answer is
        wrong, that goes to OpenAI, and a suggestion drawn from it may go to Cohere. The text of a search through MCP goes
        to both.
      </p>
      <p>
        The site first removes any email address, phone number or similar identifier that it recognises. It sends neither
        company your visitor ID or your IP address.
      </p>
      <p>
        By default, OpenAI keeps what it receives for up to 30 days, or longer where the law or safety requires it. Cohere
        deletes what it logs after 30 days, unless the law or a contract requires it to keep it, or the use is flagged as
        possibly breaking its terms.
      </p>
      {/* The dashboard setting of the account that COHERE_API_KEY belongs to: check it again before changing accounts. */}
      <p>In the settings of its Cohere account, the site has switched off the use of its data to train Cohere’s models.</p>
      <p><a href="https://developers.openai.com/api/docs/guides/your-data">OpenAI’s data controls</a></p>
      <p><a href="https://cohere.com/enterprise-data-commitments">Cohere’s data commitments</a></p>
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
        listed in Shared Research, so that its link keeps working, unless it is taken down.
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
      <h2 id="taking-an-answer-down">Taking an answer down</h2>
      <p>
        To ask for an answer to be taken down, open an issue on the project’s GitHub page and give the address of the
        answer’s page, which has /answers/ in it. You need a GitHub account for this. Anyone can read what you write
        there and see your GitHub name beside it, so the request publicly ties you to the answer. Leave any
        personal detail out of it.
      </p>
      <p><a href={REPOSITORY + "/issues/new"}>Open an issue on GitHub</a></p>
      <p>
        An answer that is taken down leaves the list and its link stops working. The question and answer are deleted from
        the site’s records once they are 90 days old.
      </p>
    </RecordPage>
  );
}
