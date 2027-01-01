package com.arctechnology.zerofomo.data.db

import androidx.room.Database
import androidx.room.RoomDatabase
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase

@Database(
    entities = [EventEntity::class, FavoriteEntity::class, SubmissionEntity::class],
    // v2: countryCode + market; v3: submissions; v4: events.tz;
    // v5: events.organiser + the three confidence columns.
    // favorites and submissions are user data: every bump needs a Migration
    // in [ZeroFomoDatabase.MIGRATIONS], never a destructive fallback.
    version = 5,
    exportSchema = true,
)
abstract class ZeroFomoDatabase : RoomDatabase() {
    abstract fun eventDao(): EventDao
    abstract fun submissionDao(): SubmissionDao

    companion object {
        val MIGRATION_1_2 = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `events` ADD COLUMN `countryCode` TEXT NOT NULL DEFAULT 'BS'")
                db.execSQL("ALTER TABLE `events` ADD COLUMN `market` TEXT")
                db.execSQL("CREATE INDEX IF NOT EXISTS `index_events_countryCode` ON `events` (`countryCode`)")
            }
        }

        val MIGRATION_2_3 = object : Migration(2, 3) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL(
                    "CREATE TABLE IF NOT EXISTS `submissions` (`id` TEXT NOT NULL, " +
                        "`market` TEXT NOT NULL, `kind` TEXT NOT NULL, `text` TEXT NOT NULL, " +
                        "`url` TEXT NOT NULL, `imagePath` TEXT, `sourceHint` TEXT NOT NULL, " +
                        "`createdAtEpochMs` INTEGER NOT NULL, `status` TEXT NOT NULL, " +
                        "`attempts` INTEGER NOT NULL, `remoteId` TEXT, `error` TEXT, " +
                        "PRIMARY KEY(`id`))")
            }
        }

        val MIGRATION_3_4 = object : Migration(3, 4) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `events` ADD COLUMN `tz` TEXT")
            }
        }

        val MIGRATION_4_5 = object : Migration(4, 5) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE `events` ADD COLUMN `organiser` TEXT")
                db.execSQL("ALTER TABLE `events` ADD COLUMN `confidenceLevel` TEXT")
                db.execSQL("ALTER TABLE `events` ADD COLUMN `confidenceTrack` TEXT")
                db.execSQL("ALTER TABLE `events` ADD COLUMN `confidenceReasons` TEXT")
            }
        }

        val MIGRATIONS = arrayOf(MIGRATION_1_2, MIGRATION_2_3, MIGRATION_3_4, MIGRATION_4_5)
    }
}
