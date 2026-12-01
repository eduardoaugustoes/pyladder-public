import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

/**
 * The methods from lesson 01, in Java.
 * Lesson: lessons/0001-two-fingers-on-a-line.html
 *
 * Run:  cd lessons/code && javac SlidingWindowMethods.java && java SlidingWindowMethods
 */
public class SlidingWindowMethods {

    /** METHOD 1 -- check every piece. Theta(n^3).
     *  pieces = n(n+1)/2; letters examined = n(n+1)(n+2)/6 in the worst case. */
    static int longestUniqueNaive(String s) {
        int n = s.length(), best = 0;
        for (int i = 0; i < n; i++) {          // left end
            for (int j = i; j < n; j++) {      // right end
                if (hasNoRepeat(s, i, j)) {    // the hidden 3rd loop
                    best = Math.max(best, j - i + 1);
                }
            }
        }
        return best;
    }

    /** The third loop, written out. Costs up to (j - i + 1). */
    static boolean hasNoRepeat(String s, int i, int j) {
        Set<Character> seen = new HashSet<>();
        for (int k = i; k <= j; k++) {
            if (!seen.add(s.charAt(k))) return false;
        }
        return true;
    }

    /** METHOD 2 -- rescan: stop early at a repeat. Theta(n^2) worst case. */
    static int longestUniqueRescan(String s) {
        int n = s.length(), best = 0;
        for (int i = 0; i < n; i++) {
            Set<Character> seen = new HashSet<>();
            for (int j = i; j < n; j++) {
                if (!seen.add(s.charAt(j))) break;
            }
            best = Math.max(best, seen.size());
        }
        return best;
    }

    /** METHOD 3 -- narrow: the sliding window. Theta(n).
     *  `last[ch] >= left` is the guard: seen before does NOT mean still inside. */
    static int longestUnique(String s) {
        int[] last = new int[128];
        Arrays.fill(last, -1);
        int best = 0, left = 0;
        for (int right = 0; right < s.length(); right++) {
            char ch = s.charAt(right);
            if (last[ch] >= left) {
                left = last[ch] + 1;
            }
            last[ch] = right;
            best = Math.max(best, right - left + 1);
        }
        return best;
    }

    public static void main(String[] args) {
        String[] cases = {"abcabcbb", "bbbbb", "pwwkew", "abba", "dvdf", "tmmzuxt", "", "abac"};
        int[] expected = {3, 1, 3, 2, 3, 5, 0, 3};
        boolean ok = true;
        for (int t = 0; t < cases.length; t++) {
            int a = longestUniqueNaive(cases[t]);
            int b = longestUniqueRescan(cases[t]);
            int c = longestUnique(cases[t]);
            if (a != expected[t] || b != expected[t] || c != expected[t]) {
                ok = false;
                System.out.printf("  FAIL \"%s\": naive=%d rescan=%d window=%d expected=%d%n",
                        cases[t], a, b, c, expected[t]);
            }
        }
        System.out.println(ok
                ? "  OK   all 3 methods pass " + cases.length + " published cases"
                : "  FAILURES ABOVE");
        if (!ok) System.exit(1);
    }
}
