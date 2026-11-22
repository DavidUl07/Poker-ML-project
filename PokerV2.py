"""
I'll try to turn my "working" poker engine into one that is functional and not only just working
"""

from Cards import *
import random
from collections import Counter
from itertools import combinations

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
    def __init__(self, playerNum = 5, startingChips=10000):
        self.startingChips =startingChips
        self.players = [Player(i+1, startingChips) for i in range(playerNum)]
        self.deck = baseDeck.copy()
        self.river = []
        self.pot = 0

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

        if player.chipcount < call_amount + 100:
            actions.remove("raise")

        return random.choice(actions)

    def BettingRound(self):
        current_bet = 0
        min_raise = 100

        active_players = [
            p for p in self.players
            if not p.folded and not p.all_in
        ]

        pending = active_players.copy()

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
                amount = min(call_amount, player.chipcount)

                player.chipcount -= amount
                player.bet_this_round += amount
                self.pot += amount

                if player.chipcount == 0:
                    player.all_in = True

            elif action == "raise":
                self.putChips(player, call_amount + min_raise )

                if player.chipcount < call_amount + min_raise:
                    raise ValueError("Insufficient chips to raise")

                amount = call_amount + min_raise

                player.chipcount -= amount
                player.bet_this_round += amount
                self.pot += amount

                current_bet = player.bet_this_round

                # Other players must respond to the raise
                pending = [
                    p for p in self.players
                    if not p.folded
                    and not p.all_in
                    and p != player
                ]

            else:
                raise ValueError("Invalid bot action")

        for p in self.players:
            p.bet_this_round = 0

    def RotateSeats(self):
        self.players.append(self.players.pop(0))

    def CheckWinners(self):
        contenders = [p for p in self.players if not p.folded]
        best = min(p.status for p in contenders)
        return [p for p in contenders if p.status == best]

    def DealRiver(self, n):
        for i in range(n):
            current_card = random.choice(self.deck)
            self.river.append(current_card)
            self.deck.remove(current_card)

    def CheckPlayerBust(self):
        self.players[:] = [p for p in self.players if p.chipcount > 0]

    def showdown(self):
        contenders = [p for p in self.players if not p.folded]

        if len(contenders) > 1:
            for p in contenders:
                cards = p.hand + self.river
                p.status = min(get_hand_status(h) for h in combinations(cards, 5))

        winners = self.CheckWinners()
        self.pay_winners(winners)

    def pay_winners(self, winners):
        share, remainder = divmod(self.pot, len(winners))
        for w in winners:
            w.chipcount += share
        winners[0].chipcount += remainder   # odd chip goes to the first winner
        self.pot = 0

    def putChips(self, player, amount):
        player.chipcount -= amount
        player.bet_this_round += amount
        player.totalBet += amount
        self.pot += amount
        if player.chipcount == 0:
            player.all_in = True


#Functions the execute the game

    def playHand(self):
        self.newHand()
        self.DealFirstCards()
        self.BettingRound()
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



if __name__ == "__main__":
    game = PokerGame(playerNum=5)
    wins = {p.name: 0 for p in game.players}
    ties = {p.name: 0 for p in game.players}
    for i in range(1):
        game.playHand()
        winners = game.CheckWinners()
        for w in winners:
            if len(winners) == 1:
                wins[w.name] += 1
            else:
                ties[w.name] += 1

    print("Outright wins:", wins)
    print("Split pots:   ", ties)
