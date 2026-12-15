package com.arctechnology.zerofomo.ui.confidence

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Info
import androidx.compose.material.icons.filled.KeyboardArrowDown
import androidx.compose.material.icons.filled.KeyboardArrowUp
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.arctechnology.zerofomo.R
import com.arctechnology.zerofomo.model.Confidence
import com.arctechnology.zerofomo.model.ConfidenceLevel

/** Level colour: the theme's primary for high, a neutral for medium, the
 *  error colour for low. The bar count carries the same meaning, so the
 *  level never depends on colour alone. */
@Composable
fun ConfidenceLevel.tint(): Color = when (this) {
    ConfidenceLevel.HIGH -> MaterialTheme.colorScheme.primary
    ConfidenceLevel.MEDIUM -> MaterialTheme.colorScheme.onSurfaceVariant
    ConfidenceLevel.LOW -> MaterialTheme.colorScheme.error
}

/** Three rising bars, [ConfidenceLevel.bars] of them filled. Decorative:
 *  callers supply the spoken label. */
@Composable
fun ConfidenceBars(level: ConfidenceLevel, modifier: Modifier = Modifier, height: Dp = 14.dp) {
    val on = level.tint()
    val off = MaterialTheme.colorScheme.outlineVariant
    Canvas(modifier.size(width = height * 1.15f, height = height)) {
        val gap = size.width * 0.14f
        val barWidth = (size.width - gap * 2) / 3
        val radius = CornerRadius(barWidth * 0.3f)
        for (i in 0 until 3) {
            val barHeight = size.height * (0.45f + 0.275f * i)
            drawRoundRect(
                color = if (i < level.bars) on else off,
                topLeft = Offset(i * (barWidth + gap), size.height - barHeight),
                size = Size(barWidth, barHeight),
                cornerRadius = radius,
            )
        }
    }
}

/** Feed card: the bars alone in a quiet pill, read out as "High confidence". */
@Composable
fun ConfidencePill(confidence: Confidence, modifier: Modifier = Modifier) {
    val label = stringResource(confidence.level.labelRes)
    Surface(
        color = MaterialTheme.colorScheme.surfaceVariant,
        shape = RoundedCornerShape(50),
        modifier = modifier.clearAndSetSemantics { contentDescription = label },
    ) {
        ConfidenceBars(confidence.level, Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
            height = 13.dp)
    }
}

/** Detail page: the level, and on tap the reasons behind it plus the fixed
 *  line saying what the level is and is not. */
@Composable
fun ConfidenceSection(confidence: Confidence, modifier: Modifier = Modifier) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    Surface(
        color = MaterialTheme.colorScheme.surfaceVariant.copy(alpha = 0.5f),
        shape = RoundedCornerShape(14.dp),
        modifier = modifier.fillMaxWidth(),
    ) {
        Column {
            Row(
                Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .clickable(
                        role = Role.Button,
                        onClickLabel = stringResource(R.string.confidence_why_action),
                    ) { expanded = !expanded }
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                ConfidenceBars(confidence.level, height = 18.dp)
                Spacer(Modifier.width(12.dp))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(confidence.level.labelRes),
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold)
                    Text(stringResource(R.string.confidence_section_caption),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Icon(
                    if (expanded) Icons.Default.KeyboardArrowUp else Icons.Default.KeyboardArrowDown,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            AnimatedVisibility(expanded) {
                Column(
                    Modifier.padding(start = 14.dp, end = 14.dp, bottom = 14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    confidence.reasons.forEach { reason ->
                        Row(verticalAlignment = Alignment.Top) {
                            Icon(
                                if (reason.supports) Icons.Default.Check else Icons.Default.Info,
                                contentDescription = null,
                                modifier = Modifier.size(18.dp),
                                tint = if (reason.supports) MaterialTheme.colorScheme.primary
                                else MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            Spacer(Modifier.width(10.dp))
                            Text(stringResource(reason.textRes),
                                style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                    Text(stringResource(R.string.confidence_disclaimer),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}

/** Shown above the ticket link when a low-confidence listing may cost money. */
@Composable
fun ConfidenceCaution(modifier: Modifier = Modifier) {
    Surface(
        color = MaterialTheme.colorScheme.errorContainer,
        contentColor = MaterialTheme.colorScheme.onErrorContainer,
        shape = RoundedCornerShape(14.dp),
        modifier = modifier.fillMaxWidth(),
    ) {
        Row(Modifier.padding(horizontal = 14.dp, vertical = 12.dp),
            verticalAlignment = Alignment.Top) {
            Icon(Icons.Default.Warning, contentDescription = null, modifier = Modifier.size(20.dp))
            Spacer(Modifier.width(10.dp))
            Text(stringResource(R.string.confidence_caution_paid),
                style = MaterialTheme.typography.bodyMedium)
        }
    }
}
