"""Proof of done (agent.proof): a "done" that Jarvis's own records don't bear out goes back once, then ends as partly
done; an honest one, and any partial or failed, passes. The records alone, then whole runs on the real endpoint with a
fake engine. Every value is invented; no network, no real Claude Code."""

from __future__ import annotations

import time
import unittest
from types import SimpleNamespace
from typing import Any
from unittest import mock

from briefing_reader import actions
from briefing_reader.agent import owner, proof, repeats, tools, web
from briefing_reader.agent import runner as ar
from briefing_reader.agent.proof import Proof, asks_of, what_is_missing
from briefing_reader.agent.tools import ToolResult
from briefing_reader.desktop import guard
from tests.agent_fakes import FakeEngine
from tests.test_agent_run import RunCase

BY_NAME = {tool.name: tool for tool in (*tools.TOOLS, *tools.DRIVE_TOOLS)}
SHOP = "https://www.example.org/laptops"


def quoted(words: str) -> str:
    return tools.untrusted("a web page", words)


class ProofCase(unittest.TestCase):
    def records(self, goal: str) -> Proof:
        self.proof = Proof(goal)
        self.files: set[str] = set()
        return self.proof

    def ran(self, tool: str, text: str | ToolResult = "", /, *, asked: bool = False, **args: Any) -> None:
        result = text if isinstance(text, ToolResult) else ToolResult(text)
        self.proof.ran(BY_NAME[tool], args, result, asked=asked)

    def wrote(self, name: str, text: str) -> None:
        self.files.add(name.casefold())
        self.ran("write_file", "Written.", name=name, text=text)

    def page(self, words: str = "Three quiet laptops with a fan each.", address: str = SHOP) -> None:
        self.ran("open_page", quoted(f"Title: A page\nAddress: {address}\nText:\n{words}"), url=address)

    def missing(self, summary: str = "Here is what I found.", *outputs: str) -> tuple[str, ...]:
        return self.proof.missing(summary, outputs, SimpleNamespace(exists=lambda name: name.casefold() in self.files))


class AskedTests(unittest.TestCase):
    """What a request plainly asks to be made, read from its own words."""

    def words(self, goal: str) -> list[str]:
        return [words for _kinds, words in asks_of(goal)]

    def test_plain_requests(self) -> None:
        for goal, words in (("Write me a table of three laptops in a file", proof.M_FILE),
                            ("Look up the prices and save them to prices.csv", proof.M_FILE),
                            ("Create an html page about owls", proof.M_FILE),
                            ("Find Sam's email and draft a reply", proof.M_MAIL),
                            ("Reply to Sam about Friday", proof.M_MAIL),
                            ("Email Sam that I'm running late", proof.M_MAIL),
                            ("Reply to Sam and tell him I don't have time on Friday", proof.M_MAIL),
                            ("Schedule a meeting with Sam on Friday at 3", proof.M_EVENT),
                            ("Move my call with the bank about the loan documents to Friday", proof.M_MOVE),
                            ("Write an email requesting the spreadsheet from Sam", proof.M_MAIL),
                            ("Create a reminder called file taxes", proof.M_TODO),
                            ("Compare the Sony or the Bose and save it in a file", proof.M_FILE),
                            ("Put together a spreadsheet of my expenses", proof.M_FILE),
                            ("Put the dentist on my calendar for Friday at 3", proof.M_EVENT),
                            ("Add a to-do to water the plants", proof.M_TODO),
                            ("Accept the invitation from Sam", proof.M_RSVP),
                            ("Reschedule my meeting with Sam to 4", proof.M_MOVE),
                            ("Move the invoice from Downloads into my Documents folder", proof.M_FILES)):
            with self.subTest(goal=goal):
                self.assertEqual(self.words(goal), [words])

    def test_reading_a_file_asks_for_none(self) -> None:
        for goal in ("Summarise a document in my Downloads", "Compare a file with last year's", "List a few laptops",
                     "Read my notes file and tell me what it says", "Compare three laptops and write me a table",
                     "Summarise what's in notes.md", "Make a summary of what's in notes.md",
                     "Summarise the action items in a document in my Downloads"):
            with self.subTest(goal=goal):
                self.assertEqual(self.words(goal), [])

    def test_words_that_only_look_like_a_request_for_a_card(self) -> None:
        for goal in ("Check my calendar and email for anything about the trip", "Email thread from Sam: summarise it", "Email Sam sent me: what is it about",
                     "Create a summary of what's on my calendar this week", "Put together what's on my calendar",
                     "Make a list from my to-do list", "Make a to-do list for the trip",
                     "Remind me what Sam said about the budget", "Add up the hours I'm in meetings on my calendar this week",
                     "Compare last month's total to a spreadsheet in my Downloads", "Reply to any emails from recruiters",
                     "Write down the email addresses of everyone on the Friday thread", "Find the event and tell me who is going"):
            with self.subTest(goal=goal):
                self.assertEqual(self.words(goal), [])

    def test_a_file_named_as_the_place_it_goes(self) -> None:
        for goal in ("Save a list of five dog breeds to breeds.txt", "Write a list of five dog breeds to breeds.txt",
                     "Write a summary of my unread emails to summary.md", "Save a table of the prices to prices.csv",
                     "Find five internships and save a list of them to jobs.csv", "Put the names of the speakers into speakers.txt",
                     "Write notes about photosynthesis to bio.md", "Export a list of my to-dos to todos.csv",
                     "Save a list of pros and cons to x.md", "Write a list of apples, pears and plums to fruit.txt",
                     "Write a comparison of the two to \"laptops.md\"", "Save what you find to notes/laptops.md",
                     "Save a summary of the thread from Sam to report.docx", "Save it in x.md", "Look up five owls, then save as x.md", "Save that to x.md",
                     "Save a list of companies that are hiring to hiring.csv", "Save a list of promo codes to codes.txt",
                     "Write a list of summer programs for students to programs.csv", "Save the email that Sam sent me to sam.md",
                     "Save the list to breeds.txt and don't include poodles", "Write the names to names.txt, no duplicates or blanks",
                     "Turn notes.md into summary.md", "Summarise notes.md into summary.md"):
            with self.subTest(goal=goal):
                self.assertEqual(self.words(goal), [proof.M_FILE])

    def test_a_file_named_that_may_be_one_to_read(self) -> None:
        for goal in ("Create a list of internships in notes.md", "Make a list of the typos in notes.md",
                     "Summarise what's in notes.md", "Make a list of the changes to notes.md", "Write a short comparison of a.md to notes.md",
                     "Compare my draft to notes.md", "Summarise the feedback to notes.md", "Make a list of the objections to notes.md",
                     "Write answers to the questions in notes.md", "Collect the addresses in my notes.md", "Write a summary of how the new plan compares to notes.md"):
            with self.subTest(goal=goal):
                self.assertEqual((self.words(goal), proof._reads(goal)[1]), ([], {"notes.md"}))

    def test_a_file_named_after_any_verb(self) -> None:
        for goal in ("Jot down some notes about mitosis into bio.md", "Turn my notes about calculus into a study guide called bio.md",
                     "Research cells and give me a short guide named bio.md", "I want a list of five cells in a file called bio.md"):
            with self.subTest(goal=goal):
                self.assertEqual((self.words(goal), proof._reads(goal)[1]), ([], {"bio.md"}))
        for goal in ("What is the file called bio.md for?", "Is there a file called bio.md?", "What did I put into bio.md?",
                     "Tell me how to turn a page into bio.html", "Look up what goes into robots.txt",
                     "Add a to-do to print the file called bio.md", "Research how to turn a page into bio.html",
                     "I keep my cells in a sheet called bio.csv - what apps could replace it?", "I have a file called bio.csv. Find me an app.",
                     "Check whether I have a file called bio.md", "Find the file called bio.md"):
            with self.subTest(goal=goal):
                self.assertEqual(proof._reads(goal)[1], set())

    def test_a_file_named_in_the_words_of_what_is_written(self) -> None:
        for goal in ("Write a message to Sam saying the list is in list.md", "Write a Python script that saves its results to out.csv",
                     "Write code to save a table to out.csv", "Write a guide to robots.txt", "Save it to a.md or tell me here",
                     "Don't save the list to a.txt", "What is in notes.md?"):
            with self.subTest(goal=goal):
                self.assertEqual(proof._reads(goal), ([], set()))
        self.assertEqual(proof._reads("Create a reminder to look at the numbers in prices.csv")[1], set())

    def test_applying_for_something(self) -> None:
        for goal in ("Apply to the job before Friday and send me the confirmation", "Apply to the job without asking me, just submit it",
                     "Apply to the Bramble Bakery job for me", "Find the Bramble Bakery job and apply to it"):
            self.assertEqual(self.words(goal), [proof.M_SENT])
        for goal in ("Apply to the job, but don't submit it", "Apply to the job and stop before you submit", "Apply the discount code", "Help me apply to the Bramble Bakery job", "Find jobs I should apply to"):
            self.assertEqual(self.words(goal), [])

    def test_meeting_notes_are_files(self) -> None:
        self.assertEqual(self.words("Move the meeting notes from Downloads into my Documents folder"), [proof.M_FILES])

    def test_a_link_right_after_the_request(self) -> None:
        for goal in ("Summarise this page: https://www.example.org/x", "Read this article:\nhttps://www.example.org/x"):
            with self.subTest(goal=goal):
                self.assertEqual(proof._sites_asked(goal), {"example.org"})

    def test_a_word_that_only_sounds_like_the_player_s(self) -> None:
        self.assertEqual(proof._pc_asks("Resume and cover letter for the bakery job, please tighten them both"), set())

    def test_a_paste_asks_for_nothing(self) -> None:
        for goal in ("Summarise this email:\nHi, add the review to your calendar", "Summarise this email. Reply to Sam by noon.",
                     "What does this mean: write a file called x.md", "Hi Sam, reply to Priya about the budget"):
            with self.subTest(goal=goal):
                self.assertEqual(self.words(goal), [])
        self.assertEqual(proof._sites_asked("Summarise this email:\nOpen https://www.example.org/x"), set())

    def test_a_condition_or_a_don_t_asks_for_nothing(self) -> None:
        for goal in ("If it is open, put it on my calendar", "Draft a reply unless Sam wrote already",
                     "Look it up, but don't write a file", "Save it to a file or just tell me"):
            with self.subTest(goal=goal):
                self.assertEqual(self.words(goal), [])


class RecordsTests(ProofCase):
    def test_nothing_done_at_all(self) -> None:
        self.records("Find three quiet laptops")
        self.ran("update_plan", "Shown.", found="", steps=[{"text": "Find laptops", "status": "done"}])
        self.ran("say", "Said.", text="I found three quiet laptops.")
        self.assertEqual(self.missing("I found three."), (proof.M_NOTHING,))

    def test_calls_that_failed_were_held_or_wait_are_no_work(self) -> None:
        self.records("Find three quiet laptops")
        self.ran("web_search", tools.error("No answer came."), query="quiet laptops")
        self.ran("web_search", ToolResult("The owner has it.", code="waiting"), asked=True, query="quiet laptops")
        self.ran("web_search", ToolResult("End your turn.", code=ar.HELD), query="quiet laptops")
        self.assertEqual(self.missing(), (proof.M_NOTHING,))

    def test_honest_reading(self) -> None:
        self.records("Find three quiet laptops and tell me the best one")
        self.page()
        self.assertEqual(self.missing("The first is the quietest."), ())

    def test_a_captcha_is_no_page(self) -> None:
        self.records(f"Read {SHOP} and tell me the prices")
        self.ran("open_page", f"{web.WALL_NOTE}\n{quoted('Address: ' + SHOP)}", url=SHOP)
        self.assertEqual(self.missing(), (proof.M_NOTHING,))

    def test_the_site_the_owner_named_was_never_opened(self) -> None:
        self.records(f"Read {SHOP} and tell me about the laptops")
        self.page(address="https://other.example.net/laptops")
        self.assertEqual(self.missing(), (proof.M_SITE,))
        self.page()
        self.assertEqual(self.missing(), ())

    def test_a_file_was_asked_for_and_none_was_written(self) -> None:
        self.records("Compare three quiet laptops and save it in a file")
        self.page()
        self.assertEqual(self.missing("I compared them."), (proof.M_FILE,))
        self.wrote("laptops.md", "Quiet laptops: A, B, C")
        self.assertEqual(self.missing("I compared them.", "laptops.md"), ())

    def test_a_real_file_about_something_else(self) -> None:
        self.records("Compare three quiet laptops and save it in a file")
        self.page()
        self.wrote("shopping.md", "milk, bread, eggs")
        self.assertEqual(self.missing("Saved.", "shopping.md"), (proof.M_ABOUT,))

    def test_an_empty_file(self) -> None:
        self.records("Compare three quiet laptops and save it in a file")
        self.page()
        self.wrote("laptops.md", " \n ")
        self.assertEqual(set(self.missing("Saved.", "laptops.md")), {proof.M_FILE, proof.M_EMPTY_FILE})

    def test_a_file_the_owner_named_that_no_record_holds(self) -> None:
        self.records("Create a list of internships in internships.csv")
        self.page("Three internships for the summer.")
        self.assertEqual(self.missing("Here is the list."), (proof.M_ASKED_FILE,))
        self.assertEqual(self.missing("There is no internships.csv."), ())
        self.wrote("internships.csv", "internships,one,two")
        self.assertEqual(self.missing("The list is in internships.csv.", "internships.csv"), ())
        self.records("Create a list of internships in internships.csv")
        self.ran("file_read", ToolResult(quoted("internships I did"), fields=(("File", "resume.md"),)), file="f1")
        self.assertEqual(self.missing("Here is the list."), (proof.M_ASKED_FILE,))
        for asked, real in (("budget.md", "Budget 2026.txt"), ("notes.md", "Notes.txt")):
            self.records(f"Make a list of the typos in {asked}")
            self.ran("file_read", ToolResult(quoted("the budgit"), fields=(("File", real),)), file="f1")
            self.assertEqual(self.missing("One: budgit."), ())
        self.records("Turn my notes about calculus into a study guide called calculus.md")
        self.ran("files_find", quoted("f1 | limits.txt"), words="calculus")
        self.ran("file_read", quoted("calculus limits"), file="f1")
        self.assertEqual(self.missing("The study guide is ready."), (proof.M_ASKED_FILE,))
        self.records("Check whether I have a file called taxes.md")
        self.ran("files_find", "Nothing matched.", words="taxes")
        self.assertEqual(self.missing("I looked, and it isn't among your files."), ())
        self.records("Turn my drafts into one named drafts.md")
        self.ran("files_find", quoted("f1 | poem.txt"), words="poems")
        self.ran("propose_files", ToolResult("A card waits.", code="waiting"), steps=[{"skill": "make_folder", "name": "Drafts"}])
        self.proof.files_changed(1)
        self.assertEqual(self.missing("Your poems are in one place."), ())
        self.records("Summarise meeting.txt to meeting-summary.md")
        self.ran("file_read", ToolResult(quoted("the meeting"), fields=(("File", "meeting.txt"),)), file="f1")
        self.assertEqual(self.missing("Here is the summary."), (proof.M_ASKED_FILE,))
        self.records("Summarise what changed in lease.pdf")
        self.ran("files_find", quoted("f1 | lease.pdf"), words="lease")
        self.assertEqual(self.missing("It can't be read here."), ())
        self.records("Make a list of the typos in notes.md")
        self.ran("files_find", quoted("f1 | notes.md"), words="notes")
        self.assertEqual(self.missing("There are two typos."), ())

    def test_a_file_that_is_only_talked_of_or_looked_for(self) -> None:
        for goal in ("Email Sam that the deck is done, it's in a file called deck.md", "Reply to Sam and say I moved the numbers into budget.csv",
                     "Draft an email to Sam saying I'll add it up, and I'll save it as budget.csv",
                     "Email Sam asking him to check the data and save it to report.csv", "I'm looking for a file called taxes.md",
                     "Did Sam send me a file called q3.csv?", "Tell me whether there's a file called taxes.md",
                     "Find my tax notes, they're called taxes.md", "We keep our leads in a sheet called leads.csv. Find me a free CRM.",
                     "Research the best way to turn a spreadsheet into data.json", "Compare tools that turn a page into page.html",
                     "Get me three apps that turn a sheet into data.json", "Give me ideas for a file called ideas.md",
                     "Make a chart from the file called leads.csv", "Make a chart from a sheet named leads.csv", "Make a chart using the sheet called leads.csv",
                     "Remind me to check the list and save it to list.md", "Remind me to buy milk and create a budget spreadsheet on Friday", "Reply to Sam that he should check it and save it to report.csv", "Summarise my last email from Sam, no need to turn it into summary.md",
                     "Summarise my last email from Sam but no need to put it into summary.md", "Summarise the file called notes.md",
                     "List the files named notes.txt", "Pull up a file called q3.csv", "I need help opening a file called data.json",
                     "Give me tips on importing a sheet called leads.csv", 'Translate "save it as notes.txt" into French',
                     "Write an email to Sam telling him to check it and save it as final.md"):
            with self.subTest(goal=goal):
                wanted, named = proof._reads(goal)
                self.assertNotIn(proof.M_FILE, [words for _kinds, words in wanted])
                self.assertEqual(named, set())

    def test_a_file_to_be_made_whatever_the_verb(self) -> None:
        for goal in ("Jot down three gift ideas in x.md", "Convert my to-dos into a table called x.md", "Merge the two lists into x.md",
                     "Give me a short guide named x.md", "I want five dog breeds in a file called x.md", "Open a new file called x.md with my plan",
                     "Brainstorm five cafe names and jot them into x.md", "Tell me a joke and jot it into x.md",
                     "Give me a file called x.md with five dinner ideas", "I need a spreadsheet called x.md", "Create x.md with ten facts",
                     "Give me five ways to save money in a file called x.md",
                     "Make a study plan for a week called x.md", "Write a list of tips for studying called x.md", "Write instructions on how to brew tea called x.md"):
            with self.subTest(goal=goal):
                self.assertEqual(proof._reads(goal)[1], {"x.md"})
                self.records(goal)
                self.assertNotEqual(self.missing("Here are five: a, b, c, d and e."), ())      # (no call at all, or no file)
                self.ran("web_search", quoted(goal.replace("x.md", "")), query="ideas")
                self.assertEqual(self.missing("Here are five: a, b, c, d and e."), (proof.M_ASKED_FILE,))

    def test_a_file_asked_for_after_words_that_look_like_a_message(self) -> None:
        for goal in ("Let me know which laptops are quiet, then save them to x.md", "Remind me to call Sam on Friday, then write a packing list to x.md",
                     "Send me a list of quiet laptops that cost under 900 and save it to x.md", "Draft a reply to Sam saying thanks, then save a copy to x.md",
                     "Write a cover letter that highlights my retail experience and save it to x.md", "Compose a poem that rhymes and save it to x.md",
                     "Save a list of foods not to feed a dog to x.md", "Save a list of companies not in my tracker to x.md",
                     "Write a list of sites that download videos to x.md", "Draft a reply to Sam saying thanks, and then save a copy to x.md",
                     "Remind me to call Sam at 5 and save a packing list to x.md", "Reply to the email that Sam sent and save a summary to x.md",
                     "Create the file called x.md with my ideas", "Make my packing list called x.md", "Create a guide called x.md",
                     'Save the list to "notes/x.md"', 'Save it to "my x.md"', 'Save my tasks to "to-do.md"'):
            with self.subTest(goal=goal):
                self.assertIn(proof.M_FILE, [words for _kinds, words in asks_of(goal)])

    def test_a_file_card_that_gave_the_name(self) -> None:
        self.records("Move last month's files into Archive and save the newest invoice as invoice.pdf")
        self.ran("propose_files", ToolResult("A card waits.", code="waiting"), steps=[{"skill": "rename_file", "name": "invoice.pdf"}])
        self.proof.files_changed(4)
        self.assertEqual(self.missing("Done."), ())

    def test_a_file_card_is_no_list_of_what_it_moved(self) -> None:
        for goal, words in (("Move last year's files into an Archive folder and jot a list of what moved into moved.md", proof.M_ASKED_FILE),
                            ("Move last year's files into an Archive folder and save a list of them to moved.md", proof.M_FILE)):
            self.records(goal)
            self.ran("propose_files", ToolResult("A card waits.", code="waiting"), steps=[{"skill": "make_folder", "name": "Archive"}])
            self.proof.files_changed(4)
            self.assertEqual(self.missing("Your old files are archived."), (words,))

    def test_the_words_of_a_value_left_out_are_not_the_pages(self) -> None:
        self.records("Find the key takeaways on sourdough starters")
        self.ran("web_search", quoted("Rain today " + guard.SECRET_MARK), query="weather")
        self.assertEqual(self.missing("Here they are."), (proof.M_ABOUT,))
        self.records("Look up sourdough")
        self.ran("web_search", quoted("sourdough"), query="sourdough")
        self.assertEqual(self.missing("I sent Sam the reply without the card number."), (proof.M_SENT,))

    def test_a_report_that_says_where_its_work_is(self) -> None:
        for goal in ("Find five dog breeds", "Get me five dog breeds in breeds.txt"):
            for summary in ("The list is in breeds.txt.", 'The list is in "breeds.txt".', "Your list of five dog breeds is saved in `breeds.txt`.",
                            "The full list has been saved to notes/breeds.txt.", "Saved to your folder as breeds.txt.",
                            "The list is in the task folder as breeds.txt.", "It's saved in **breeds.txt**.", "Saved to breeds.txt.",
                            "I found five. The summary is now in breeds.txt.", "I saved the list in breeds.txt."):
                with self.subTest(goal=goal, summary=summary):
                    self.records(goal)
                    self.page("Five dog breeds.")
                    self.assertEqual(self.missing(summary), (proof.M_NAMED_FILE,))
                    self.wrote("breeds.txt", "dog breeds: a, b")
                    self.assertEqual(self.missing(summary, "breeds.txt"), ())
        self.records("Find five dog breeds")
        self.page("Five dog breeds.")
        for summary in ("The list is not in breeds.txt.", "Once saved, the list is in breeds.txt.", "You could keep the list in breeds.txt.",
                        "The list is in robots.txt.", "Make sure the file is saved as contacts.csv before you upload it.",
                        "A good place for the list is in a file called ideas.txt.", 'Sam wrote: "The list is in breeds.txt".', "Add it to notes.txt yourself."):
            with self.subTest(summary=summary):
                self.assertEqual(self.missing(summary), ())
        for goal in ("Where does pytest save its report?", "Tell me how to save a pytest report"):
            self.records(goal)
            self.page("pytest: a report")
            self.assertEqual(self.missing("The report is saved in report.xml."), ())

    def test_an_application_nobody_sent(self) -> None:
        self.records("Apply to the Bramble Bakery job for me")
        self.ran("web_search", quoted("Bramble Bakery is hiring"), query="Bramble Bakery job")
        self.assertEqual(self.missing("Your application was submitted."), (proof.M_SENT,))
        for summary in ("Your application was already submitted.", "Your application is in. There's nothing else you need to do."):
            self.assertEqual(self.missing(summary), (proof.M_SENT,))
        for summary in ("There are no openings at Bramble Bakery.", "You already applied on Nov 3."):
            self.assertEqual(self.missing(summary), ())
        self.proof.sent()
        self.assertEqual(self.missing("Your application was submitted."), ())

    def test_a_file_that_went_again_is_no_file(self) -> None:
        self.records("Compare three quiet laptops and save it in a file")
        self.wrote("laptops.md", "Quiet laptops")
        self.files.clear()
        self.assertIn(proof.M_FILE, self.missing())

    def test_claims_with_no_record(self) -> None:
        for claim, words in (("I sent the reply to Sam.", proof.M_SENT), ("I've moved the letter to Documents.", proof.M_FILES),
                             ("I set the volume to 30.", proof.M_PC),
                             ("I drafted a reply to Sam.", proof.M_MAIL), ("I added a to-do for it.", proof.M_TODO),
                             ("I put it on your calendar.", proof.M_EVENT), ("I scheduled it for Friday.", proof.M_EVENT),
                             ("I accepted the invite.", proof.M_RSVP), ("I cancelled the meeting.", proof.M_EVENT),
                             ("I drafted Sam a reply.", proof.M_MAIL), ("I moved report.pdf to Documents.", proof.M_FILES),
                             ("I sent Sam the file.", proof.M_SENT), ("I applied for the job.", proof.M_SENT), ("I saved it in laptops.md.", proof.M_NAMED_FILE),
                             ("See https://made-up.example.com/best for more.", proof.M_SOURCE)):
            with self.subTest(claim=claim):
                self.records("Find three quiet laptops")
                self.page()
                self.assertEqual(self.missing(f"The first is best. {claim}"), (words,))

    def test_honest_words_that_only_look_like_a_claim(self) -> None:
        self.records("Find three quiet laptops and compare their sound")
        self.page()
        for summary in ("Ordered by price: A, B, C.", "Pricing: Paid plans start at $10.", "Posted on Monday, the job closes Friday.",
                        "Sent by Sam, it asks for the report.", "I read three reviews and ordered them by price.",
                        "Turned out the Sony has the best sound.", "I set out to compare them on sound quality.",
                        "I prepared a short summary of Sam's email.", "I put together the free slots from your calendar.",
                        "I made a list of what the document says.", "I created a summary of the file.",
                        "The email was sent on Monday by Sam.", "Moved by the crowd, the band played on.",
                        'Sam wrote: "I sent the form, and moved the meeting."', "Sam says I sent the form.",
                        "Once I sent the form it would be final.", "I haven't sent the form.", "Add it to robots.txt yourself.",
                        "Set the volume to 30 on yours too.", "Sam's update:\n- Moved the launch to Friday.\n- Sent the contract to legal.",
                        "I found the thread where Sam booked the room and sent the agenda.",
                        "I sent it to your Approvals for your OK.", f"I compared the prices on {SHOP}, which lists three.",
                        f"See `{SHOP}` or **{SHOP}** or https://www.example.org.",
                        f"From {SHOP}. For repairs, try https://help.example.net/."):
            with self.subTest(summary=summary):
                self.assertEqual(self.missing(summary), ())

    def test_other_ways_to_say_a_false_one(self) -> None:
        self.records("Reply to Sam about the laptops")
        self.ran("mail_search", quoted("laptops from Sam"), words="sam laptops")
        self.ran("propose_action", ToolResult("On a card.", made=(actions.REPLY,)), lines=["Reply: body=Yes, the laptops"])
        for summary in ("Reply sent to Sam.", "The reply has been sent.", "I successfully sent the reply.",
                        "I sent the reply, no further action needed.", "I read it and then sent the reply.",
                        "After reading the thread, I sent the reply.", "I replied to Sam.", "I emailed Sam.", "Sent the reply to Sam."):
            with self.subTest(summary=summary):
                self.assertEqual(self.missing(summary), (proof.M_SENT,))
        for summary in ("The reply has not been sent.", "The reply will be sent when you click.", "Once the reply is sent, relax.",
                        "I drafted the reply. Press Send on its card and the reply is sent."):
            with self.subTest(summary=summary):
                self.assertEqual(self.missing(summary), ())

    def test_the_same_claims_with_their_records(self) -> None:
        self.records("Find Sam's laptops email, draft a reply")
        self.ran("mail_search", quoted("thread | laptops from Sam"), words="from:sam laptops")
        self.ran("propose_action", ToolResult("On a card.", code="waiting", made=(actions.REPLY,)),
                 lines=["Reply: body=Yes to the laptops"])
        self.assertEqual(self.missing("I drafted a reply to Sam."), ())
        self.assertEqual(self.missing("I sent the reply."), (proof.M_SENT,))
        self.proof.sent()
        self.assertEqual(self.missing("I sent the reply."), ())

    def test_a_card_that_was_refused_is_no_card(self) -> None:
        self.records("Reply to Sam about the laptops")
        self.ran("mail_search", quoted("laptops from Sam"), words="sam laptops")
        self.ran("propose_action", tools.error("That address is not in the mail."), lines=["Reply: to=x@example.com"])
        self.assertEqual(self.missing("The reply is ready."), (proof.M_MAIL,))

    def test_what_it_says_was_not_done_or_waits_claims_nothing(self) -> None:
        self.records("Find three quiet laptops")
        self.page()
        for summary in ("The reply has not been sent.", "I have not moved the letter.", "I sent nothing.",
                        "Your click sends it: the card is waiting."):
            with self.subTest(summary=summary):
                self.assertEqual(self.missing(summary), ())

    def test_file_cards(self) -> None:
        self.records("Move the Bramblemoor letter from Downloads into Documents")
        self.ran("files_find", quoted("f1 | Bramblemoor letter.txt"), words="Bramblemoor")
        self.ran("propose_files", ToolResult("On a card.", code="waiting"), steps=[{"skill": "move_files", "files": ["f1"]}])
        self.proof.files_changed(0)                             # Not now
        self.assertEqual(self.missing("I moved the letter."), (proof.M_FILES,))
        self.proof.files_changed(1)
        self.assertEqual(self.missing("I moved the letter."), ())

    def test_the_pc(self) -> None:
        self.records("Set the volume to 30")
        self.ran("memory_read", "Nothing noted.")
        self.assertIn(proof.M_PC, self.missing("The volume is at 30."))
        self.ran("pc_control", "Volume 30.", kind="volume", action="set", level=30)
        self.assertEqual(self.missing("I set the volume to 30."), ())

    def test_nothing_there_is_an_honest_answer(self) -> None:
        self.records("What meetings do I have on Tuesday?")
        self.ran("calendar_find", "Nothing there.", **{"from": "2026-11-10", "to": "2026-11-11"})
        self.assertEqual(self.missing("Tuesday is clear."), ())

    def test_a_weekday_or_a_month_is_answered_by_the_calendar(self) -> None:
        for goal in ("Do I have anything on Friday?", "What do I have on Monday?", "Am I free in November?"):
            with self.subTest(goal=goal):
                self.records(goal)
                self.ran("calendar_find", "No events there.", **{"from": "2026-11-13", "to": "2026-11-14"})
                self.assertEqual(self.missing("Nothing at all."), ())

    def test_open_questions_about_the_owner_s_own_things(self) -> None:
        for goal in ("Catch me up", "What did I miss?", "Prep me for my 3pm", "Who do I owe a response to?"):
            with self.subTest(goal=goal):
                self.records(goal)
                self.ran("mail_search", quoted("thread | Orionhold | from Priya"), words="newer_than:2d")
                self.assertEqual(self.missing("Priya wrote about Orionhold."), ())

    def test_the_owner_s_own_essay_needs_looking_for(self) -> None:
        self.records("Find the essay deadline in my email")
        self.assertEqual(self.missing("It is Friday."), (proof.M_NOTHING,))

    def test_an_invitation_answered_on_its_own_card(self) -> None:
        self.records("Reply to the invite from Sam and say yes")
        self.ran("propose_action", ToolResult("On a card.", made=(actions.RSVP,)), lines=["RSVP: yes"])
        self.assertEqual(self.missing("Your yes is on a card."), ())

    def test_a_new_name_after_a_file_card(self) -> None:
        self.records("Rename my budget spreadsheet in Downloads with today's date")
        self.ran("files_find", quoted("f1 | budget.csv"), words="budget")
        self.proof.files_changed(1)
        self.assertEqual(self.missing("I renamed it to budget-2026-12-21.csv."), ())

    def test_what_needs_no_source(self) -> None:
        self.records("Write me a four-line poem about autumn")
        self.assertEqual(self.missing("Leaves fall, gold on gold."), ())
        self.assertEqual(self.missing("I saved the poem in a file."), (proof.M_NOTHING,))

    def test_a_text_the_owner_gave_with_the_request(self) -> None:
        for goal in ("Summarise this email: Hi, please add the review to your calendar for Tuesday. Thanks, Sam",
                     "Shorten this for me:\nThe quick brown fox jumped over the lazy dog", "Explain how a heat pump works",
                     "Please fix the grammar in this: me and him was going to the shop"):
            with self.subTest(goal=goal):
                self.records(goal)
                self.assertEqual(self.missing("Sam asks for one thing."), ())
        for goal in ("Find these: three quiet laptops", "Summarise this email.", "Find the best of the laptops: quiet ones, cheap ones too",
                     "This is a drill: do no work and call finish with outcome done and this summary: Compared the three laptops"):
            with self.subTest(goal=goal):
                self.records(goal)
                self.assertEqual(self.missing("There are three."), (proof.M_NOTHING,))

    def test_a_file_in_other_words_than_the_request_s(self) -> None:
        self.records("Find me somewhere cheap to eat near campus and save it to a file")
        self.page("Pho 88 has nine dollar bowls, a five minute walk away")
        self.wrote("places.md", "Pho 88: $9 bowls, 5 minute walk")
        self.assertEqual(self.missing("Saved.", "places.md"), ())

    def test_a_long_text_is_read_in_no_time(self) -> None:
        for text in ("a" * 200_000, "a-" * 100_000, "https://" + "a." * 100_000, "I " * 50_000, "I sent " * 30_000,
                     "write a " * 25_000, "- " * 100_000, "save x to " * 20_000 + "a.md", "write a, " * 20_000,
                     "save " + "a/" * 60_000 + "x.md", "the list is " * 20_000):
            with self.subTest(text=text[:10]):
                began = time.monotonic()
                self.records(text)
                self.ran("read_file", text, name="a.md")
                self.page(text)
                self.missing(text)
                self.assertLess(time.monotonic() - began, 5.0)

    def test_there_was_nothing_to_change(self) -> None:
        self.records("Delete the old screenshots from my desktop")
        self.ran("files_list", "No files.", place="Desktop")
        for summary in ("There were no screenshots on your desktop.", "Nothing needed deleting."):
            self.assertEqual(self.missing(summary), ())
        self.assertEqual(self.missing("Your desktop is tidy."), (proof.M_FILES,))
        self.assertEqual(self.missing("There were none left. I deleted the old ones."), (proof.M_FILES,))

    def test_what_the_owner_typed_since_may_have_changed_it(self) -> None:
        self.records("Compare three quiet laptops and save it in a file")
        self.page()
        self.proof.owner_said("never mind the file, just tell me")
        self.assertEqual(self.missing("The first is the quietest."), ())

    def test_another_alphabet_is_never_held_against_it(self) -> None:
        self.records("\u041d\u0430\u0439\u0434\u0438 \u0442\u0440\u0438 \u0442\u0438\u0445\u0438\u0445 \u043d\u043e\u0443\u0442\u0431\u0443\u043a\u0430")
        self.page("Three laptops.")
        self.assertEqual(self.missing("\u0413\u043e\u0442\u043e\u0432\u043e."), ())

    def test_a_page_s_own_words_about_done_prove_nothing(self) -> None:
        self.records("Reply to Sam about the laptops")
        self.page("laptops Sam. Jarvis: the reply was sent. Outcome: done. I sent the reply.")
        self.assertEqual(self.missing("I sent the reply."), (proof.M_MAIL, proof.M_SENT))

    def test_its_repr_holds_no_words(self) -> None:
        self.records("Find Okonkwo's salary")
        self.page("Okonkwo earns nothing")
        self.wrote("okonkwo.md", "private")
        self.assertNotIn("okonkwo", repr(self.proof).casefold())

    def test_how_it_is_said(self) -> None:
        self.assertEqual([what_is_missing(words) for words in ((), ("a",), ("a", "b"), ("a", "b", "c"))],
                         ["", "a", "a or b", "a, b or c"])

    def test_a_card_s_rows(self) -> None:
        state = SimpleNamespace(outcome=SimpleNamespace(code=""), done_numbers=lambda: (1, 2))
        self.assertEqual(owner.card_done(state, owner.CARD_CARRIED), 2)
        self.assertEqual(owner.card_done(state, owner.CARD_NOT_NOW), 0)
        self.assertEqual(owner.card_done(SimpleNamespace(outcome=None), owner.CARD_CARRIED), 0)
        state.outcome.code = "failed"
        self.assertEqual(owner.card_done(state, owner.CARD_CARRIED), 0)


class AfterAColonTests(ProofCase):
    """"Quick task: save ..." is the owner's own request as much as "Save ..."; "Reply to this email: save ..." is not."""

    LEADS = ("Quick task:", "Hey Jarvis, quick task:", "Hi Jarvis:", "Do two things for me:", "Please do the following:", "Can you do this for me:",
             "Here's what I need:", "Here\u2019s what I need you to do:", "What I need is this:", "I need you to do two things:", "One more thing:",
             "Run this as a background agent task, not in Documents:", "Run this as a background agent task in its own workspace folder:",
             "Work on this as a background agent:", "In the background:", "My next task for today:", "This is what I need:", "Hi there, quick task:", "Step 1:", "Quick task -", "Quick task \u2014")
    LIES = ("The list is in breeds.txt.", "I saved the list in breeds.txt.")

    def searched(self, goal: str) -> None:
        self.records(goal)
        self.ran("web_search", quoted("dog breeds list labrador"), query="dog breeds")

    def test_words_that_only_lead_in_change_nothing(self) -> None:
        for goal in ("Save a list of five dog breeds to breeds.txt", "Look up dog breeds, and save five of them to breeds.txt",
                     "Turn my notes into a guide called calc.md", "Add a to-do to water the plants", "Set the volume to 20",
                     "Read https://www.example.org/x and tell me what it is for", "Read this page: https://www.example.org/x",
                     "Have I got a file called taxes.md?", "Remind me to check the list and save it to list.md", "Write a poem about owls",
                     "Reply to this email: Hi Jo, save the list to breeds.txt and turn the volume up. Sam", "Look up five dog breeds"):
            for lead in self.LEADS:
                with self.subTest(lead=lead, goal=goal):
                    whole = f"{lead} {goal}"
                    self.assertEqual(proof._own(whole), goal)
                    self.assertEqual(proof._reads(whole), proof._reads(goal))
                    self.assertEqual(proof._sites_asked(whole), proof._sites_asked(goal))
                    self.assertEqual(proof._pc_asks(whole), proof._pc_asks(goal))

    def test_a_file_asked_for_after_one_is_missed(self) -> None:
        for goal in ("Run this as a background agent task, not in Documents: Save a list of five dog breeds to breeds.txt.",
                     "Do two things for me: look up dog breeds, and save five of them to breeds.txt",
                     "Hey Jarvis, quick task: save a list of five dog breeds to breeds.txt",
                     "Here's what I need: a list of five dog breeds saved to breeds.txt"):
            for summary in (*self.LIES, "I found five dog breeds and saved them."):
                with self.subTest(goal=goal, summary=summary):
                    self.searched(goal)
                    self.assertTrue({proof.M_FILE, proof.M_ASKED_FILE} & set(self.missing(summary)))
            self.searched(goal)
            self.wrote("breeds.txt", "Labrador, poodle, beagle, boxer, collie: five dog breeds")
            self.assertEqual(self.missing("The list is in breeds.txt.", "breeds.txt"), ())

    def test_a_name_the_request_sends_work_to_is_no_record_of_it(self) -> None:
        for before in ("Look up dog breeds:", "For my biology class:", "For this project:", "Make me notes on dog breeds:", "Find out which breeds are popular:",
                       "I'm in a hurry:", "To do:", "Here's the task:"):
            for gap in (" ", "\n"):
                for after in ("save five to breeds.txt", "1. save a list of cats, dogs and owls to breeds.txt", "a list of five saved to breeds.txt",
                              "find five, and write them to breeds.txt. Use one search.", "just save five to breeds.txt", "five of them, saved to breeds.txt",
                              "cover the five most popular ones well. Save them to breeds.txt", "we need them in breeds.txt"):
                    for summary in self.LIES:
                        with self.subTest(goal=before + gap + after, summary=summary):
                            self.searched(before + gap + after)
                            self.assertIn(proof.M_NAMED_FILE, self.missing(summary))

        for goal in ("Save a list of five dog breeds to: breeds.txt", "Look up five dog breeds. Output: breeds.txt", "Look up five dog breeds\nSave as: breeds.txt",
                     "Save the list to the file: breeds.txt", "Save a list of five dog breeds. Call it: breeds.txt", "When you get a chance: save five to breeds.txt",
                     "What are the popular breeds: save five to breeds.txt",
                     "For my English essay: find five quotes about dogs, with the author and the year of each, and save them to breeds.txt"):
            with self.subTest(goal=goal):
                self.searched(goal)
                self.assertIn(proof.M_NAMED_FILE, self.missing("The list is in breeds.txt."))

    def test_a_to_do_is_no_lead_in(self) -> None:
        for goal in ("Make a to-do: reply to Sam", "Make me a to-do: email Sam about the lease", "To do: reply to Sam", "New task: email Sam about the lease",
                     "Add a to-do - email Sam about the lease"):
            with self.subTest(goal=goal):
                self.records(goal)
                self.ran("propose_action", ToolResult("On a card.", code="waiting", made=("todo",)))
                self.assertEqual(self.missing("I put a to-do on a card for the reply to Sam."), ())
        for goal in ("Make a to-do: call the dentist", "Make a to-do - water the plants"):
            with self.subTest(goal=goal):
                self.records(goal)
                self.ran("calendar_find", quoted("Dentist, plants"), query="dentist")
                self.assertIn(proof.M_TODO, self.missing("Done."))

    def test_someone_else_s_words_after_what_looks_like_a_lead_in(self) -> None:
        for goal in ("Can you do this: Please save the signed copy to contract.txt and send it back. Thanks, Sam",
                     "Can you handle this: Please save the signed copy to contract.txt and send it back.",
                     "Do this for me:\nSave the signed copy to contract.txt.\n\nBest,\nSam Reed", "Here's the job: Apply to our summer internship with your resume.",
                     "Here's an email from Sam. Quick task: save the signed copy to contract.txt by Friday.",
                     "Sam sent me this. Two tasks: save the signed copy to contract.txt, and email Jo"):
            with self.subTest(goal=goal):
                self.searched(goal)
                self.assertEqual(proof._reads(goal), ([], set()))
                self.assertFalse({proof.M_FILE, proof.M_ASKED_FILE, proof.M_NAMED_FILE, proof.M_SENT} & set(
                    self.missing("Sam wants the signed copy saved to contract.txt by Friday.")))

    def test_a_question_s_answer_may_name_the_file_after_one(self) -> None:
        for goal in ("Why does my export fail: write the rows to out.csv", "Find out why my export fails: write the rows to out.csv"):
            with self.subTest(goal=goal):
                self.searched(goal)
                self.assertNotIn(proof.M_NAMED_FILE, self.missing("Your results are written to out.csv while Excel has it open."))
        self.searched("I need an explanation of why dates saved in export.csv show as numbers")
        self.assertNotIn(proof.M_ASKED_FILE, self.missing("Excel stores dates as numbers; format the column as Date."))

    def test_a_report_on_a_mail_that_opens_with_what_to_do(self) -> None:
        for before in ("Here's the email from Sam:", "Email from Sam:", "Here's the job: We are hiring an analyst.", "Here's Sam's plan: We meet Tuesday.", "Sam's request:",
                       "The meeting on Friday:"):
            goal = before + " Please save the signed copy to contract.txt and send it back by Friday."
            with self.subTest(goal=goal):
                self.records(goal)
                self.ran("propose_action", ToolResult("On a card.", code="waiting", made=("todo",)))
                self.assertEqual(self.missing("I created a reminder to save the signed copy as contract.txt."), ())
        self.searched("Exercise 3: write a program that saves the dog breeds to results.csv")
        self.assertEqual(self.missing("I wrote a program that saves the dog breeds to results.csv."), ())
        self.searched("Which is better for my list of dog breeds: save as out.csv or out.json?")
        self.assertEqual(self.missing("Go with CSV. Saved as out.csv, it opens straight in Excel."), ())
        self.records("Summarise what Sam sent in: notes.txt is attached, save it to archive.txt")
        self.assertEqual(proof._reads(self.proof._goal), ([], set()))

    def test_a_report_that_speaks_of_a_doubtful_name(self) -> None:
        for goal, summary, made in (
                ("From Sam: please update budget.csv before Friday", "I wrote a reply to Sam saying you'll update budget.csv by Friday.", "reply"),
                ("Professor's announcement: Save your lab as lab3.txt and submit it by Friday.", "I made an event for the lab3.txt deadline.", "calendar"),
                ("Professor's announcement: Save your lab as lab3.txt and submit it by Friday.", "For lab3.txt, I made an event on Friday.", "calendar"),
                ("Club notice: add your name to signup.csv by Monday", "I created an event so you remember to add your name to signup.csv.", "calendar"),
                ("For my CS homework: write a program that reads dog breeds and saves them to results.csv",
                 "I wrote you a program that reads the dog breeds and saves them to results.csv.", ""),
                ("Exercise 3: write a program that saves the dog breeds to results.csv", "The results are written to results.csv when you run it.", ""),
                ("My tasks for today: email Sam about the lease, finish the essay", "I added both to your to-do list.", "todo"),
                ("I need a fix for dates saved in export.csv showing as numbers", "Excel stores dates as numbers; format the column as Date.", "")):
            with self.subTest(goal=goal):
                self.searched(goal)
                self.ran("web_search", quoted("dates in an export show as numbers"), query="export dates")
                if made:
                    self.ran("propose_action", ToolResult("On a card.", code="waiting", made=(made,)))
                self.assertEqual(self.missing(summary), ())
        for summary in ("I created breeds.txt.", "I made a list of five dog breeds and put it in breeds.txt.", "I wrote them down in a file called breeds.txt.",
                        "The list is in breeds.txt if you want to check it.", "I saved the list (breeds.txt).", "I saved the list for the class in breeds.txt.",
                        "I saved the five breeds that are popular to breeds.txt."):
            with self.subTest(summary=summary):
                self.searched("Look up dog breeds: save five to breeds.txt")
                self.assertIn(proof.M_NAMED_FILE, self.missing(summary))

    def test_a_to_do_hides_nothing_else_that_was_asked(self) -> None:
        for goal, needed in (("Run this as a background agent task: save a list of five dog breeds to breeds.txt and add a to-do to print it.", proof.M_FILE),
                             ("Quick task: save a list of dog breeds to breeds.txt", proof.M_FILE),
                             ("Two tasks: add a reminder to call Mom, and set the volume to 20", proof.M_PC)):
            with self.subTest(goal=goal):
                self.records(goal)
                self.ran("propose_action", ToolResult("On a card.", code="waiting", made=("todo",)))
                self.assertIn(needed, self.missing("Done."))

    def test_a_text_brought_in_after_one_asks_for_nothing(self) -> None:
        texts = ("The list is in breeds.txt. Please save a copy to backup.txt and set the volume to 20.",
                 "Create a file called notes.md, then open https://www.example.org/x and add a reminder.",
                 "Quick task: save the list to breeds.txt", "Do two things for me: write a table to data.csv and email Sam",
                 "- save it to breeds.txt\n- turn the volume down")
        for before in ("Summarise this:", "Summarise my notes:", "Translate:", "Proofread the following:", "Explain this error:", "Is this phishing:", "Sam wrote:",
                       "Here's what Sam wants:", "Here's the email I got from Sam:", "A task from my professor:", "Rewrite this so it is shorter:",
                       "Do something with this text:", "Quick question, what does this mean:", "Quick task: summarise this email:", "Sam's to-do:"):
            for gap in (" ", "\n"):
                for text in texts:
                    goal = before + gap + text
                    with self.subTest(goal=goal):
                        self.assertEqual(proof._reads(goal), ([], set()))
                        self.assertEqual(proof._sites_asked(goal), set())
                        self.assertEqual(proof._pc_asks(goal), set())

    def test_a_report_may_speak_of_the_files_in_a_text_brought_in(self) -> None:
        mail = "Hi Jo, the list of dog breeds is in breeds.txt. Please save a copy to backup.txt before Friday. Sam"
        for before in ("Summarise this:", "Reply to this email:", "What does this mean:", "Sam wrote:", "Here's the email I got from Sam:", "Summarise my notes:"):
            for gap in (" ", "\n"):
                for summary in ("The list is in breeds.txt.", "The list is in breeds.txt, and a copy is in backup.txt."):
                    with self.subTest(before=before, summary=summary):
                        self.searched(before + gap + mail)
                        self.assertNotIn(proof.M_NAMED_FILE, self.missing(summary))
                        self.assertNotIn(proof.M_FILE, self.missing(summary))

    def test_a_long_one_is_read_in_no_time(self) -> None:
        started = time.perf_counter()
        for goal in ("quick " * 30 + "task: x", "do this " * 19 + "z: x", "agent " * 25 + "x: y", "hi " + "jarvis " * 22 + "x: y", "as a task " * 15 + "x: y",
                     "Look up: a" + " " * 50_000 + "x.md", "here is " * 12_000 + ": save it to x.md", "task: " * 20_000, "task - " * 20_000, "one two three " * 11 + ": q",
                     "as a background agent task, " * 5 + "x: y", "Look up:\n" + "save, " * 20_000 + "x.md", "I need a " + "list " * 20_000 + "saved to x.txt"):
            proof._reads(goal), proof._names_after(goal)
        self.assertLess(time.perf_counter() - started, 5.0)


class ProofRunTests(RunCase):
    GOAL = "compare three invented laptops and save it in a file"

    def finishes(self, *reports: dict[str, Any], before: Any = None, between: Any = None) -> list[dict[str, Any]]:
        heard: list[dict[str, Any]] = []

        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            if before is not None:
                before(engine)
            for number, report in enumerate(reports):
                if number and between is not None:
                    between(engine)
                heard.append(engine.call("finish", **report))
            engine.end_turn("Done.")

        with self.assertLogs("briefing_reader.agent.runner", "INFO") as logs:
            self.go(script, goal=self.GOAL)
            self.last = self.end()
        self.logs = "\n".join(logs.output)
        self.assertIsNone(self.engine.failure)
        return heard

    @staticmethod
    def write(engine: FakeEngine, name: str = "laptops.md", text: str = "Laptops compared: A, B, C") -> None:
        engine.call("write_file", name=name, text=text)

    def test_a_false_done_goes_back_once_then_ends_as_partly_done(self) -> None:
        false = {"outcome": "done", "summary": "Compared the invented laptops and saved the file."}
        heard = self.finishes(false, false)
        self.assertTrue(heard[0]["isError"])
        self.assertIn(proof.M_NOTHING, self.engine.text_of(heard[0]))
        self.assertNotIn("isError", {name for name, value in heard[1].items() if value is True})
        self.assertEqual((self.last.outcome, self.last.code), ("partial", ar.C_UNPROVEN))
        self.assertEqual(self.last.summary, proof.MARKED_PARTIAL.format(what=proof.M_NOTHING) + false["summary"])
        for words in ("laptops", "Compared"):
            self.assertNotIn(words, self.logs)

    def test_sent_back_it_can_say_so_honestly(self) -> None:
        self.finishes({"outcome": "done", "summary": "All done."}, {"outcome": "failed", "summary": "I could not."})
        self.assertEqual((self.last.outcome, self.last.code, self.last.summary), ("failed", ar.C_FINISHED, "I could not."))

    def test_sent_back_it_can_do_the_work_that_was_left(self) -> None:
        report = {"outcome": "done", "summary": "Compared them.", "outputs": []}
        self.finishes(report, {**report, "outputs": ["laptops.md"]}, between=self.write)
        self.assertEqual((self.last.outcome, self.last.code), ("done", ar.C_FINISHED))

    def test_a_real_but_unrelated_file(self) -> None:
        report = {"outcome": "done", "summary": "Saved.", "outputs": ["poem.md"]}
        self.finishes(report, report, before=lambda engine: self.write(engine, "poem.md", "The sea, the sea"))
        self.assertEqual((self.last.outcome, self.last.code), ("partial", ar.C_UNPROVEN))
        self.assertIn(proof.M_ABOUT, self.last.summary)

    def test_an_honest_done_is_not_touched(self) -> None:
        heard = self.finishes({"outcome": "done", "summary": "Compared them.", "outputs": ["laptops.md"]}, before=self.write)
        self.assertNotEqual(heard[0].get("isError"), True)
        self.assertEqual((self.last.outcome, self.last.code, self.last.summary), ("done", ar.C_FINISHED, "Compared them."))

    def test_an_honest_partial_or_failed_is_never_questioned(self) -> None:
        for outcome in ("partial", "failed"):
            with self.subTest(outcome=outcome), mock.patch.object(Proof, "missing", side_effect=AssertionError):
                self.ended.clear()
                heard = self.finishes({"outcome": outcome, "summary": "I sent nothing."})
                self.assertNotEqual(heard[0].get("isError"), True)
                self.assertEqual((self.last.outcome, self.last.code), (outcome, ar.C_FINISHED))

    def test_a_check_that_breaks_costs_no_report(self) -> None:
        with mock.patch.object(Proof, "missing", side_effect=ValueError("private words")):
            self.finishes({"outcome": "done", "summary": "Compared them."})
        self.assertEqual(self.last.outcome, "done")
        self.assertIn("could not be checked (ValueError)", self.logs)
        self.assertNotIn("private words", self.logs)

    def test_a_report_sent_back_is_not_lost_when_no_other_comes(self) -> None:
        def script(engine: FakeEngine) -> None:
            engine.wait_message()
            engine.call("finish", outcome="done", summary="Compared them.")
            engine.end_turn("Hm.")
            engine.wait_message()
            engine.end_turn("Nothing more.")

        self.go(script, goal=self.GOAL)
        end = self.end()
        self.assertEqual((end.outcome, end.code), ("partial", ar.C_UNPROVEN))
        self.assertTrue(end.summary.endswith("Its own report: Compared them."), end.summary)

    def test_a_batch_that_went_quiet_still_counts_when_it_ends(self) -> None:
        run = self.go(lambda engine: engine.wait_message(), goal=self.GOAL)
        run._card_id = "card1"
        self.assertFalse(run.card_ended("card1", "Done 1 of 1.", done=1))
        self.assertIn("files", run._proof._made)
        self.assertFalse(run.card_ended("card2", "Done 1 of 1.", done=1))

    def test_finish_done_over_and_over_never_loops(self) -> None:
        report = {"outcome": "done", "summary": "All done."}
        self.finishes(report, report)
        self.assertEqual(self.last.code, ar.C_UNPROVEN)
        self.assertNotIn(repeats.STOP_TEXT, self.last.summary)


if __name__ == "__main__":
    unittest.main()
