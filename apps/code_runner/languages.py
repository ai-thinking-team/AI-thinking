"""The programming languages a learner can hand in."""
from dataclasses import dataclass

from django.utils.translation import gettext_lazy as _


@dataclass(frozen=True)
class Language:
    name: str
    # What the code editor calls it.
    mode: str
    # Per test.
    seconds: int
    # What the editor starts with; {note} becomes a comment in the learner's language.
    template: str
    # Roughly what a browser downloads the first time, in MB.
    download: int = 0


NOTE = _('Read the input, then print only what the exercise asks for.')
MEMORY_MB = 256

LANGUAGES = {
    'cpp': Language('C++17', 'text/x-c++src', 2, '''#include <bits/stdc++.h>
using namespace std;

int main() {
    // {note}

    return 0;
}
''', 27),
    'c': Language('C17', 'text/x-csrc', 2, '''#include <stdio.h>

int main(void) {
    // {note}

    return 0;
}
''', 27),
    'java': Language('Java', 'text/x-java', 4, '''import java.util.*;

public class Main {
    public static void main(String[] args) {
        Scanner in = new Scanner(System.in);
        // {note}

    }
}
''', 4),
    'python': Language('Python 3', 'text/x-python', 5, '''# {note}

''', 6),
    'javascript': Language('JavaScript', 'text/javascript', 2, '''const lines = require('fs').readFileSync(0, 'utf8').split('\\n');
// {note}

'''),
}
