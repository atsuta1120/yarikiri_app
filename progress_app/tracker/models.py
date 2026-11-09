from django.db import models


class Goal(models.Model):
    DIFFICULTY_CHOICES = [
        ('small', '小'),
        ('medium', '中'),
        ('large', '大'),
    ]

    TAG_CHOICES = [
        ('未分類', '未分類'),
        ('学習', '学習'),
        ('健康', '健康'),
        ('お金', 'お金'),
        ('仕事', '仕事'),
        ('生活改善', '生活改善'),
        ('趣味', '趣味'),
        ('創作', '創作'),
        ('人間関係', '人間関係'),
    ]

    title = models.CharField(max_length=255)

    difficulty = models.CharField(
        max_length=10,
        choices=DIFFICULTY_CHOICES,
    )

    # 小=1 / 中=3 / 大=5 を保持するカラム
    weight = models.IntegerField()

    is_done = models.BooleanField(default=False)

    # 「この目標は何日分か」を表す日付
    date = models.DateField()

    created_at = models.DateTimeField(auto_now_add=True)

    client_id = models.CharField(max_length=36, db_index=True, null=True, blank=True)

    tag = models.CharField(max_length=50, choices=TAG_CHOICES, blank=True, default='未分類')

    # 紐づく中期・長期の目標（任意）
    objective = models.ForeignKey(
        'Objective', on_delete=models.SET_NULL, null=True, blank=True, related_name='daily_goals'
    )


class Reaction(models.Model):
    REACTION_CHOICES = [
        ('fire', '🔥'),
        ('clap', '👏'),
        ('muscle', '💪'),
    ]

    goal = models.ForeignKey(Goal, on_delete=models.CASCADE, related_name='reactions')
    client_id = models.CharField(max_length=36, db_index=True)
    reaction_type = models.CharField(max_length=10, choices=REACTION_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('goal', 'client_id', 'reaction_type')


class GoalView(models.Model):
    goal = models.ForeignKey(Goal, on_delete=models.CASCADE, related_name='views')
    client_id = models.CharField(max_length=36, db_index=True)
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('goal', 'client_id')


class ClientSetting(models.Model):
    """client_id ごとの設定。行が無いユーザーはデフォルト値で扱う"""

    RESET_HOUR_CHOICES = [(h, f'{h}:00') for h in range(0, 7)]

    client_id = models.CharField(max_length=36, unique=True)
    # 「今日」が切り替わる時刻（日本時間）。3なら深夜3時までは前日扱い
    reset_hour = models.IntegerField(choices=RESET_HOUR_CHOICES, default=0)


class Objective(models.Model):
    """中期・長期の目標。長期 → 中期 → 日々の目標（Goal）の3階層で紐づけられる"""

    LEVEL_CHOICES = [
        ('mid', '中期'),
        ('long', '長期'),
    ]

    client_id = models.CharField(max_length=36, db_index=True)
    title = models.CharField(max_length=255)
    level = models.CharField(max_length=10, choices=LEVEL_CHOICES)
    # 中期目標だけが長期目標を親に持てる
    parent = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='children'
    )
    deadline = models.DateField()
    is_done = models.BooleanField(default=False)
    tag = models.CharField(max_length=50, choices=Goal.TAG_CHOICES, default='未分類')
    created_at = models.DateTimeField(auto_now_add=True)


class ObjectiveReaction(models.Model):
    objective = models.ForeignKey(Objective, on_delete=models.CASCADE, related_name='reactions')
    client_id = models.CharField(max_length=36, db_index=True)
    reaction_type = models.CharField(max_length=10, choices=Reaction.REACTION_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('objective', 'client_id', 'reaction_type')


class ObjectiveView(models.Model):
    objective = models.ForeignKey(Objective, on_delete=models.CASCADE, related_name='views')
    client_id = models.CharField(max_length=36, db_index=True)
    viewed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('objective', 'client_id')
