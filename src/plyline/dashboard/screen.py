"""The screen plyline dashboard opens. The only module that imports Textual, which only the dashboard extra installs"""
from textual.app import App
from textual.widgets import Footer, Header


class Dashboard(App):
    BINDINGS = [("q", "quit", "Quit")]

    def __init__(self, bases, repo):
        super().__init__()
        self.title = ", ".join(bases)
        self.sub_title = repo

    def compose(self):
        yield Header()
        yield Footer()
