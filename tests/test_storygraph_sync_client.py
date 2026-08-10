import unittest
from unittest.mock import Mock

from src.db.models import State, StorygraphDetails
from src.sync_clients.storygraph_sync_client import StorygraphSyncClient
from src.sync_clients.sync_client_interface import UpdateProgressRequest, LocatorResult


class _Book:
    def __init__(self, abs_id="a1", abs_title="Title"):
        self.abs_id = abs_id
        self.abs_title = abs_title


class TestStorygraphSyncClient(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.is_configured.return_value = True
        self.client.resolve_book.return_value = {"book_id": "sg-1"}
        self.client.update_status.return_value = True
        self.client.update_progress.return_value = True
        # Book is on the "to read" shelf and has never synced, unless a test says otherwise.
        self.client.get_read_status.return_value = 1

        self.abs_client = Mock()
        self.abs_client.get_item_details.return_value = {
            "media": {"metadata": {"title": "Title", "authorName": "Author", "isbn": "123"}}
        }
        self.database_service = Mock()
        self.database_service.get_storygraph_details.return_value = None
        self.database_service.get_state.return_value = None

        self.sync = StorygraphSyncClient(
            self.client,
            ebook_parser=Mock(),
            abs_client=self.abs_client,
            database_service=self.database_service,
        )

    def _link(self, **kwargs):
        self.database_service.get_storygraph_details.return_value = StorygraphDetails(
            abs_id="a1",
            storygraph_book_id="linked-sg-1",
            storygraph_url="https://app.thestorygraph.com/books/linked-sg-1",
            matched_by="manual",
            **kwargs,
        )

    def test_update_progress_resolves_and_updates(self):
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.5))

        result = self.sync.update_progress(book, req)

        self.assertTrue(result.success)
        self.client.resolve_book.assert_called_once()
        self.client.update_status.assert_called_once()
        self.client.update_progress.assert_called_once_with("sg-1", 0.5)

    def test_update_progress_uses_saved_storygraph_link(self):
        self._link()
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.5))

        result = self.sync.update_progress(book, req)

        self.assertTrue(result.success)
        self.client.resolve_book.assert_not_called()
        self.client.update_status.assert_called_once_with("linked-sg-1", 2)
        self.client.update_progress.assert_called_once_with("linked-sg-1", 0.5)

    def test_update_progress_prefers_saved_edition_id(self):
        self._link(storygraph_edition_id="linked-ed-1")
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.75))

        result = self.sync.update_progress(book, req)

        self.assertTrue(result.success)
        self.client.resolve_book.assert_not_called()
        self.client.update_status.assert_called_once_with("linked-ed-1", 2)
        self.client.update_progress.assert_called_once_with("linked-ed-1", 0.75)

    def test_no_status_write_when_already_currently_reading(self):
        """The bug: re-asserting "currently reading" moves the StoryGraph start date."""
        self._link()
        self.client.get_read_status.return_value = 2
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.63))

        result = self.sync.update_progress(book, req)

        self.assertTrue(result.success)
        self.client.update_status.assert_not_called()
        self.client.update_progress.assert_called_once_with("linked-sg-1", 0.63)

    def test_low_progress_never_demotes_to_to_read(self):
        """Demoting ends the read on StoryGraph; the next push would restart it today."""
        self._link()
        self.client.get_read_status.return_value = 2
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.01))

        self.sync.update_progress(book, req)

        self.client.update_status.assert_not_called()

    def test_completion_promotes_to_read(self):
        self._link()
        self.client.get_read_status.return_value = 2
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=1.0))

        self.sync.update_progress(book, req)

        self.client.update_status.assert_called_once_with("linked-sg-1", 3)

    def test_completion_is_not_rewritten_when_already_read(self):
        self._link()
        self.client.get_read_status.return_value = 3
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=1.0))

        self.sync.update_progress(book, req)

        self.client.update_status.assert_not_called()

    def test_finished_book_back_at_the_start_is_a_reread(self):
        self._link()
        self.client.get_read_status.return_value = 3
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.05))

        self.sync.update_progress(book, req)

        self.client.update_status.assert_called_once_with("linked-sg-1", 2, allow_rereading=True)

    def test_finished_book_at_high_progress_is_not_a_reread(self):
        """A finished book reporting 95% is a mismatch, not a fresh read."""
        self._link()
        self.client.get_read_status.return_value = 3
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.95))

        self.sync.update_progress(book, req)

        self.client.update_status.assert_not_called()

    def test_unknown_status_with_prior_sync_leaves_status_alone(self):
        self._link()
        self.client.get_read_status.return_value = None
        self.database_service.get_state.return_value = State(
            abs_id="a1", client_name="storygraph", percentage=0.4
        )
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.5))

        self.sync.update_progress(book, req)

        self.client.update_status.assert_not_called()

    def test_unknown_status_without_prior_sync_still_promotes(self):
        self._link()
        self.client.get_read_status.return_value = None
        self.database_service.get_state.return_value = None
        book = _Book()
        req = UpdateProgressRequest(locator_result=LocatorResult(percentage=0.5))

        self.sync.update_progress(book, req)

        self.client.update_status.assert_called_once_with("linked-sg-1", 2)

    def test_automatch_storygraph_saves_selected_edition(self):
        self.database_service.get_storygraph_details.return_value = None
        self.client.resolve_book.return_value = {"book_id": "sg-1"}
        self.client.get_book_editions.return_value = [
            {
                "id": "ed-1",
                "book_id": "ed-1",
                "title": "Paperback Edition",
                "format": "Paperback",
                "pages": 320,
                "language": "English",
                "is_audio": False,
            },
            {
                "id": "ed-2",
                "book_id": "ed-2",
                "title": "Audiobook Edition",
                "format": "Audiobook",
                "pages": 0,
                "language": "English",
                "is_audio": True,
            },
        ]
        self.client.switch_edition.return_value = True

        book = _Book()
        self.sync._automatch_storygraph(book)

        saved_details = self.database_service.save_storygraph_details.call_args.args[0]
        self.assertEqual(saved_details.storygraph_book_id, "sg-1")
        self.assertEqual(saved_details.storygraph_edition_id, "ed-1")
        self.assertEqual(saved_details.storygraph_pages, 320)
        self.assertEqual(saved_details.matched_by, "automatch")
        self.client.switch_edition.assert_called_once_with("sg-1", "ed-1")
        self.client.update_status.assert_called_once_with("ed-1", 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
