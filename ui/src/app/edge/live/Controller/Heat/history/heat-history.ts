import { CommonModule } from "@angular/common";
import { NgModule } from "@angular/core";
import { SharedModule } from "src/app/shared/shared.module";
import { ChartComponent } from "./chart/chart";
import { FlatComponent } from "./flat/flat";
import { ControllerHeatHistoryComponent } from "./new-navigation/new-navigation";
import { ControllerHeatOverviewComponent } from "./overview/overview";

@NgModule({
    imports: [CommonModule, SharedModule],
    declarations: [FlatComponent, ControllerHeatHistoryComponent, ChartComponent, ControllerHeatOverviewComponent],
    exports: [FlatComponent, ChartComponent, ControllerHeatHistoryComponent, ControllerHeatOverviewComponent],
})
export class ControllerHeat {}
