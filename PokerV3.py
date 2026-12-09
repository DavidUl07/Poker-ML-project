"""
I'll try to turn my "working" poker engine into one that is functional and not only just working
"""

from Cards import *
import random
from collections import Counter
from itertools import combinations
import numpy as np

# Discrete action space shared by the engine and the agents
FOLD, CHECK_CALL, RAISE_HALF, RAISE_POT, ALL_IN = 0, 1, 2, 3, 4
N_ACTIONS = 5
RAISE_FRACTIONS = {RAISE_HALF: 0.5, RAISE_POT: 1.0, ALL_IN: None}

class Player(object):
    def __init__ (self, name, chipcount):
        self.name = f"player{name}"
        self.chipcount = chipcount
        self.hand = []
        self.status = ()
        self.bet_this_round = 0
        self.folded = False
        self.all_in = False
        self.totalBet = 0

def get_hand_status(cards):
    values = sorted(rank_values[card.number] for card in cards)
    counts = Counter(values)
    groups = sorted(counts.values(), reverse=True)
    is_flush = len({card.symbol for card in cards}) == 1
    unique_values = sorted(counts)
    is_wheel = unique_values == [2, 3, 4, 5, 14]
    is_straight = len(unique_values) == 5 and (
        unique_values[-1] - unique_values[0] == 4 or is_wheel
    )

    # Order by group size first, then by card value
    # (e.g. full house 9-9-9-4-4 -> [9, 4]; two pair K-K-7-7-2 -> [13, 7, 2])
    ordered = sorted(counts, key=lambda v: (counts[v], v), reverse=True)

    # The wheel (A-2-3-4-5) is a 5-high straight, not ace-high
    if is_wheel:
        ordered = [5, 4, 3, 2, 1]

    tiebreak = tuple(-v for v in ordered)

    if is_straight and is_flush:
        category = 1 if unique_values[-1] == 14 and unique_values[0] == 10 else 2
    elif groups[0] == 4:
        category = 3
    elif groups == [3, 2]:
        category = 4
    elif is_flush:
        category = 5
    elif is_straight:
        category = 6
    elif groups[0] == 3:
        category = 7
    elif groups == [2, 2, 1]:
        category = 8
    elif groups[0] == 2:
        category = 9
    else:
        category = 10

    return (category, tiebreak)

class PokerGame(object):
    def __init__(self, playerNum = 5, startingChips=10000, smallBlind=50, bigBlind=100):
        self.startingChips =startingChips
        self.smallBlind = smallBlind
        self.bigBlind = bigBlind
        self.players = [Player(i+1, startingChips) for i in range(playerNum)]
        self.deck = baseDeck.copy()
        self.river = []
        self.pot = 0
        self.minRaise = bigBlind

    def newHand(self):
        self.pot = 0
        self.river.clear()
        self.deck = baseDeck.copy()
        for p in self.players:
            p.hand.clear()
            p.bet_this_round = 0
            p.folded = False
            p.all_in = False
            p.status = ()
            p.totalBet = 0
        self.RotateSeats()

    def DealFirstCards(self):
        for i in range(2):
            for p in self.players:
                current_card = random.choice(self.deck)
                p.hand.append(current_card)
                self.deck.remove(current_card)

    def BotDecision(self, player, call_amount, current_bet):

        if call_amount == 0:
            actions = ["stay", "raise"]

        else:
            actions = ["fold", "call", "raise"]

        if player.chipcount < call_amount + self.bigBlind:
            actions.remove("raise")

        return random.choice(actions)

    def PostBlinds(self):
        """players[0] is the dealer, [1] small blind, [2] big blind (heads-up: dealer is SB)."""
        n = len(self.players)
        sb, bb = (0, 1) if n == 2 else (1, 2)
        for idx, blind in ((sb, self.smallBlind), (bb, self.bigBlind)):
            p = self.players[idx]
            self.putChips(p, min(blind, p.chipcount))

    def ActionOrder(self, preflop):
        """Seat order for a betting round, starting with whoever acts first."""
        n = len(self.players)
        if preflop:
            start = 0 if n == 2 else 3 % n      # first player after the big blind
        else:
            start = 1 if n == 2 else 1          # first player after the dealer
        return self.players[start:] + self.players[:start]

    def BettingRound(self, preflop=False):
        min_raise = self.bigBlind
        # preflop the blinds are already in, so the bet to match is the highest blind
        current_bet = max(p.bet_this_round for p in self.players)

        pending = [
            p for p in self.ActionOrder(preflop)
            if not p.folded and not p.all_in
        ]

        while pending and sum(not p.folded for p in self.players) > 1:

            player = pending.pop(0)

            call_amount = current_bet - player.bet_this_round

            action = self.BotDecision(player, call_amount, current_bet)

            if action == "fold":
                player.folded = True

            elif action == "stay":
                if call_amount != 0:
                    raise ValueError("Cannot stay when facing a bet")

            elif action == "call":
                self.putChips(player, min(call_amount, player.chipcount))

            elif action == "raise":
                self.putChips(player, call_amount + min_raise)
                current_bet = player.bet_this_round

                # Everyone else still in must respond, in seat order after the raiser
                order = self.ActionOrder(preflop)
                i = order.index(player)
                pending = [
                    p for p in order[i + 1:] + order[:i]
                    if not p.folded and not p.all_in
                ]

            else:
                raise ValueError("Invalid bot action")

        for p in self.players:
            p.bet_this_round = 0

    def RotateSeats(self):
        self.players.append(self.players.pop(0))

    def CheckWinners(self, eligible=None):
        contenders = eligible if eligible is not None else [p for p in self.players if not p.folded]
        best = min(p.status for p in contenders)
        return [p for p in contenders if p.status == best]

    def DealRiver(self, n):
        for i in range(n):
            current_card = random.choice(self.deck)
            self.river.append(current_card)
            self.deck.remove(current_card)

    def CheckPlayerBust(self):
        self.players[:] = [p for p in self.players if p.chipcount > 0]

    def ReturnUncalledBet(self):
        """If the biggest bettor put in more than anyone else matched, give the excess back."""
        ordered = sorted(self.players, key=lambda p: p.totalBet, reverse=True)
        if len(ordered) < 2:
            return
        top, second = ordered[0], ordered[1]
        excess = top.totalBet - second.totalBet
        if excess > 0:
            top.chipcount += excess
            top.totalBet -= excess
            self.pot -= excess

    def BuildPots(self):
        """
        Split self.pot into a main pot and side pots using each player's totalBet.
        Returns a list of (amount, eligible_players). Folded players' chips stay
        in the pots but they can't win them.
        """
        levels = sorted({p.totalBet for p in self.players if p.totalBet > 0})
        pots = []
        prev = 0
        for level in levels:
            amount = sum(min(p.totalBet, level) - min(p.totalBet, prev)
                         for p in self.players)
            eligible = [p for p in self.players
                        if p.totalBet >= level and not p.folded]
            if not eligible and pots:
                # nobody left who covered this level: fold it into the previous pot
                pots[-1] = (pots[-1][0] + amount, pots[-1][1])
            elif eligible:
                # merge with previous pot if the eligible set is identical
                if pots and set(pots[-1][1]) == set(eligible):
                    pots[-1] = (pots[-1][0] + amount, pots[-1][1])
                else:
                    pots.append((amount, eligible))
            prev = level
        return pots

    def showdown(self):
        self.ReturnUncalledBet()
        contenders = [p for p in self.players if not p.folded]

        if len(contenders) > 1:
            for p in contenders:
                cards = p.hand + self.river
                p.status = min(get_hand_status(h) for h in combinations(cards, 5))

        for amount, eligible in self.BuildPots():
            winners = self.CheckWinners(eligible)
            self.pay_winners(winners, amount)
        self.pot = 0

    def pay_winners(self, winners, amount):
        share, remainder = divmod(amount, len(winners))
        for w in winners:
            w.chipcount += share
        winners[0].chipcount += remainder   # odd chip goes to the first winner

    def putChips(self, player, amount):
        player.chipcount -= amount
        player.bet_this_round += amount
        player.totalBet += amount
        self.pot += amount
        if player.chipcount == 0:
            player.all_in = True

    def LegalActions(self, player, currentBet):
        legal = [CHECK_CALL]
        toCall = currentBet - player.bet_this_round
        if toCall > 0:
            legal.append(FOLD)
        if player.chipcount > toCall:
            legal.append(RAISE_HALF); legal.append(RAISE_POT); legal.append(ALL_IN)
        return legal

    def RaiseTarget(self, player, currentBet, action):
        toCall = currentBet - player.bet_this_round
        if action == ALL_IN:
            totalBet = player.bet_this_round + player.chipcount
        elif action == RAISE_HALF:
            totalBet = min(max(int((toCall + self.pot) / 2) + currentBet, currentBet + self.minRaise), player.bet_this_round + player.chipcount)
        elif action == RAISE_POT:
            totalBet = min(max(currentBet + toCall + self.pot, currentBet + self.minRaise), player.bet_this_round + player.chipcount)
        else:
            raise ValueError(f'RaiseTarget called with non-raise action {action}')
        return totalBet




#Functions the execute the game

    def playHand(self):
        self.newHand()
        self.PostBlinds()
        self.DealFirstCards()
        self.BettingRound(preflop=True)
        self.DealRiver(3)
        self.BettingRound()
        self.DealRiver(1)
        self.BettingRound()
        self.DealRiver(1)
        self.BettingRound()
        self.showdown()

    def playGame(self):
        """Play hands until one player has all the chips."""
        while len(self.players) > 1:
            self.playHand()
            self.CheckPlayerBust()

"""
if __name__ == "__main__":
    game = PokerGame(playerNum=5)
    game.playGame()
    for p in game.players:
        print(p.name, p.chipcount)
"""


"""
if __name__ == "__main__":
    game = PokerGame(playerNum=5)
    wins = {p.name: 0 for p in game.players}
    ties = {p.name: 0 for p in game.players}
    for i in range(10000):
        game.playHand()
        winners = game.CheckWinners()
        for w in winners:
            if len(winners) == 1:
                wins[w.name] += 1
            else:
                ties[w.name] += 1

    print("Outright wins:", wins)
    print("Split pots:   ", ties)
"""