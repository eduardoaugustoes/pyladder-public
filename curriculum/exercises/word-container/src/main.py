"""Run me first."""

from word_list import WordList
from solver import Solver
from words import load_words


def main() -> None:
    words = load_words("words_small.txt")
    print("Input words:", words)

    word_list = WordList(words)
    print("Valid words:", word_list.get_words())

    solver = Solver(word_list)
    print("Container words:", solver.find_containers())


if __name__ == "__main__":
    main()
